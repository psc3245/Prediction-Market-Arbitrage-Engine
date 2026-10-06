"""
Behavior tests (no LLM, no network) for the verdict handling, request payload,
logging levels, keyword-group precision, MatchResult stats and the report.
"""
import sys
import types
from collections import Counter
from datetime import datetime
from pathlib import Path

import pytest
import spacy

ROOT_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT_DIR))

import generate_pairs
import main as main_module
import util.log as log_module
import util.match_markets as match_markets
from util.log import LogLevel, log
from util.market_processor import LookupTable, MarketPreprocessor
from util.match_markets import CandidatePair, CandidatePairGenerator, LLM_Verifier

nlp = spacy.load("en_core_web_lg")
pre = MarketPreprocessor(nlp)


def make_pair(**overrides):
    values = dict(
        polymarket_id="P1", polymarket_question="pm question",
        pm_deadline=(None, None), pm_cands=["Bitcoin"], pm_rest=["hit"],
        kalshi_id="K1", kalshi_question="kalshi question",
        k_deadline=(None, None), k_cands=["Bitcoin"], k_rest=["hit"],
    )
    values.update(overrides)
    return CandidatePair(**values)


class FakeResponse:
    def __init__(self, text):
        self._text = text

    def raise_for_status(self):
        pass

    def json(self):
        return {"response": self._text}


@pytest.fixture
def ollama(monkeypatch):
    """Patch httpx.post; returns a dict holding the reply text and the last payload."""
    state = {"reply": '{"match": true, "reason": "r"}', "payload": None}

    def fake_post(url, json=None, timeout=None):
        state["payload"] = json
        return FakeResponse(state["reply"])

    monkeypatch.setattr(match_markets.httpx, "post", fake_post)
    return state


@pytest.fixture(autouse=True)
def no_ollama_retry_sleep(monkeypatch):
    monkeypatch.setattr(match_markets, "_sleep", lambda seconds: None)


@pytest.fixture(autouse=True)
def restore_log_level():
    original = log_module.LOG_LEVEL
    yield
    log_module.set_level(original)


# ----------------------------------------------------------------------
# Verdict handling: only a real JSON boolean may confirm a match
# ----------------------------------------------------------------------
@pytest.mark.parametrize("reply, expected, outcome", [
    ('{"match": true, "reason": "r"}', True, "match_True"),
    ('{"match": false, "reason": "r"}', False, "match_False"),
    ('{"match": "true", "reason": "r"}', None, "match_invalid"),
    ('{"match": "false", "reason": "r"}', None, "match_invalid"),
    ('{"match": 1, "reason": "r"}', None, "match_invalid"),
    ('{"match": null, "reason": "r"}', None, "match_invalid"),
    ('{"reason": "no verdict key"}', None, "match_invalid"),
    ('not json at all', None, "parse_failure"),
])
def test_llm_verdict_is_strictly_boolean(ollama, reply, expected, outcome):
    ollama["reply"] = reply
    verifier = LLM_Verifier()

    assert verifier.llm_check_pair(make_pair()) is expected
    assert verifier.call_outcomes[outcome] == 1


def test_llm_request_failure_is_not_a_match(monkeypatch):
    def boom(*args, **kwargs):
        raise match_markets.httpx.ConnectError("ollama is down")

    monkeypatch.setattr(match_markets.httpx, "post", boom)
    verifier = LLM_Verifier()

    assert verifier.llm_check_pair(make_pair()) is None
    assert verifier.call_outcomes["request_failure"] == 1


def test_pipeline_ignores_non_boolean_verdicts(monkeypatch):
    class StringTrueVerifier:
        call_outcomes = Counter()

        def llm_check_pair(self, pair):
            return "true"

    pm = [types.SimpleNamespace(platform="polymarket", market_id="P1", question="KC vs BUF",
                                match_key="KC vs BUF", url="", close_time=None)]
    k = [types.SimpleNamespace(platform="kalshi", market_id="K1", question="Chiefs vs Bills",
                               match_key="Chiefs vs Bills", url="", close_time=None)]

    class Client:
        def __init__(self, markets):
            self.markets = markets

        async def list_all_markets(self):
            return self.markets

    monkeypatch.setattr(generate_pairs, "KalshiClient", lambda: Client(k))
    monkeypatch.setattr(generate_pairs, "PMClient", lambda: Client(pm))
    monkeypatch.setattr(generate_pairs, "LLM_Verifier", StringTrueVerifier)

    import asyncio
    result = asyncio.run(generate_pairs.match())

    assert result.confirmed == []


# ----------------------------------------------------------------------
# Request payload
# ----------------------------------------------------------------------
def test_temperature_is_sent_inside_options(ollama):
    LLM_Verifier().llm_check_pair(make_pair())
    payload = ollama["payload"]

    assert payload["options"]["temperature"] == 0.0
    assert "temperature" not in payload, "Ollama ignores a top-level temperature"


def test_payload_uses_system_prompt_and_json_format(ollama):
    LLM_Verifier().llm_check_pair(make_pair())
    payload = ollama["payload"]

    assert payload["format"] == "json"
    assert payload["stream"] is False
    assert payload["system"] == match_markets.VERIFIER_SYSTEM_PROMPT
    assert "Golden Boot" in payload["system"]
    assert "Golden Boot" not in payload["prompt"], "shared rules belong in the system prompt only"


# ----------------------------------------------------------------------
# Logging levels
# ----------------------------------------------------------------------
def test_off_prints_nothing(capsys):
    log_module.set_level(LogLevel.OFF)
    log(LogLevel.LOW, "low message")
    log(LogLevel.HIGH, "high message")
    assert capsys.readouterr().out == ""


def test_low_prints_low_but_not_high(capsys):
    log_module.set_level(LogLevel.LOW)
    log(LogLevel.LOW, "low message")
    log(LogLevel.HIGH, "high message")
    out = capsys.readouterr().out
    assert "low message" in out
    assert "high message" not in out


def test_high_prints_everything(capsys):
    log_module.set_level(LogLevel.HIGH)
    log(LogLevel.LOW, "low message")
    log(LogLevel.HIGH, "high message")
    out = capsys.readouterr().out
    assert "low message" in out and "high message" in out


def test_verdict_lines_only_appear_at_high(ollama, capsys):
    log_module.set_level(LogLevel.LOW)
    LLM_Verifier().llm_check_pair(make_pair())
    assert "verdict=" not in capsys.readouterr().out

    log_module.set_level(LogLevel.HIGH)
    LLM_Verifier().llm_check_pair(make_pair())
    assert "verdict=True" in capsys.readouterr().out


def test_failures_are_visible_at_low(ollama, capsys):
    ollama["reply"] = "garbage"
    log_module.set_level(LogLevel.LOW)
    LLM_Verifier().llm_check_pair(make_pair())
    assert "parse failure" in capsys.readouterr().out


def test_failures_are_silent_when_off(ollama, capsys):
    ollama["reply"] = "garbage"
    log_module.set_level(LogLevel.OFF)
    LLM_Verifier().llm_check_pair(make_pair())
    assert capsys.readouterr().out == ""


# ----------------------------------------------------------------------
# Weak keyword groups must not create candidates on their own
# ----------------------------------------------------------------------
def processed(platform, market_id, question):
    return pre.preprocess(types.SimpleNamespace(
        platform=platform, market_id=market_id, question=question,
        match_key=question, url="", close_time=None,
    ))


def test_unrelated_elections_are_not_blocking_candidates():
    table = LookupTable()
    iran = processed("kalshi", "K1", "Will Iran hold a presidential election before 2027?")
    others = [
        processed("polymarket", "P1", "Will Olivia Chow win the Toronto mayoral election?"),
        processed("polymarket", "P2", "Will Lula win the Brazilian presidential election?"),
        processed("polymarket", "P3", "Will a Republican win the Alaska governor election?"),
    ]
    table.add(iran)
    for m in others:
        table.add(m)

    found = {row.market.market.market_id for row in table.sorted_lookup_by_market(iran)}
    assert not found & {"P1", "P2", "P3"}


def test_same_election_with_shared_entity_is_still_found():
    table = LookupTable()
    k = processed("kalshi", "K1", "Will Iran hold a presidential election before 2027?")
    p = processed("polymarket", "P1", "Will Iran hold a presidential election in 2026?")
    table.add(k)
    table.add(p)

    found = {row.market.market.market_id for row in table.sorted_lookup_by_market(k)}
    assert "P1" in found


def test_weak_group_alone_does_not_make_a_candidate_pair():
    gen = CandidatePairGenerator(nlp)
    pair = gen.create_candidate_pair(
        "P1", "Will Mary Peltola win the Alaska governor election?",
        "K1", "Will Iran hold a presidential election?",
    )
    assert pair is None
    assert gen.reject_reasons["no_entity_or_keyword_overlap"] == 1


def test_noisy_single_word_keywords_are_gone():
    import util.text_extraction as text_extraction
    for question in ["Will the un-named bidder win?", "Will they link the accounts?",
                     "Will the dot-com bubble burst?", "Will he coin a phrase?"]:
        assert text_extraction.get_keyword_group_ids(question) == set()


# ----------------------------------------------------------------------
# MatchResult and report
# ----------------------------------------------------------------------
def sample_result():
    pair = make_pair(
        kalshi_question="KC vs BUF", polymarket_question="Chiefs vs Bills",
        k_close_time=datetime(2026, 12, 1), pm_close_time=datetime(2026, 12, 3),
        same_matchup=True,
    )
    return generate_pairs.MatchResult(
        kalshi_matches=[pair], pm_matches=[],
        kalshi_fetched=100, pm_fetched=200, potential_matches=50, candidate_pairs=5,
        llm_outcomes={"match_True": 1, "match_False": 4},
        reject_reasons={"accepted": 5, "numeric_one_side_only": 15},
        runtime_seconds=12.5,
    )


def test_match_result_derived_fields():
    result = sample_result()
    assert len(result.confirmed) == 1
    assert result.llm_calls == 5


def test_report_contains_funnel_and_pairs():
    report = main_module.format_report(sample_result())
    assert "kalshi=100" in report and "polymarket=200" in report
    assert "numeric_one_side_only" in report
    assert "KC vs BUF" in report and "Chiefs vs Bills" in report
    assert "close-time delta 2.0d" in report
    assert "team matchup" in report


def test_report_handles_empty_result():
    report = main_module.format_report(generate_pairs.MatchResult())
    assert "CONFIRMED PAIRS (0)" in report


def test_report_json_roundtrip(tmp_path):
    import json
    path = main_module.save_report(sample_result(), directory=str(tmp_path))
    data = json.loads(Path(path).read_text())
    assert data["summary"]["confirmed"] == 1
    assert data["pairs"][0]["close_time_delta_days"] == 2.0


# ----------------------------------------------------------------------
# Live-data regressions: seat-count ranges, award markets, repeat LLM calls
# ----------------------------------------------------------------------
def test_numeric_ranges_are_extracted_as_bounds():
    import util.text_extraction as te
    found = te.extract_numeric_thresholds("Will the Democratic party win 246-249 House seats?")
    assert (246.0, "ge") in found and (249.0, "le") in found


@pytest.mark.parametrize("question", [
    "Will the Democratic Party win the PA-17 House seat?",
    "Will it happen by 12-31-2026?",
    "Who wins the 2025-26 Premier League?",
])
def test_codes_dates_and_seasons_are_not_ranges(question):
    import util.text_extraction as te
    assert te.extract_numeric_thresholds(question) == []


def test_seat_range_market_is_not_paired_with_district_markets():
    gen = CandidatePairGenerator(nlp)
    pair = gen.create_candidate_pair(
        "P1", "Will the Democratic Party win the PA-17 House seat? - Chris Deluzio (D)",
        "K1", "Will the Democratic party win 246-249 House seats in the 120th Congress?",
    )
    assert pair is None
    assert gen.reject_reasons["numeric_one_side_only"] == 1


def test_same_seat_range_on_both_sides_is_still_a_candidate():
    gen = CandidatePairGenerator(nlp)
    pair = gen.create_candidate_pair(
        "P1", "Will Democrats win 246-249 House seats in the 120th Congress?",
        "K1", "Will the Democratic party win 246-249 House seats in the 120th Congress?",
    )
    assert pair is not None


def test_different_players_for_the_same_award_are_not_candidates():
    gen = CandidatePairGenerator(nlp)
    assert gen.create_candidate_pair(
        "P1", "Will Kylian Mbappe win the Ballon d'Or?",
        "K1", "Will Lamine Yamal win the Ballon d'Or?",
    ) is None


def test_award_markets_do_not_block_on_the_award_alone():
    table = LookupTable()
    k = processed("kalshi", "K1", "Will Lamine Yamal win the Ballon d'Or?")
    p = processed("polymarket", "P1", "Will Kylian Mbappe win the Ballon d'Or?")
    table.add(k)
    table.add(p)
    assert not table.sorted_lookup_by_market(k)


def test_pair_rejected_by_llm_is_not_asked_again_in_the_second_pass(monkeypatch):
    asked = []

    class RecordingVerifier:
        call_outcomes = Counter()

        def llm_check_pair(self, pair):
            asked.append((pair.kalshi_id, pair.polymarket_id))
            return False

    def raw(platform, market_id, question):
        return types.SimpleNamespace(platform=platform, market_id=market_id, question=question,
                                     match_key=question, url="", close_time=None)

    class Client:
        def __init__(self, markets):
            self.markets = markets

        async def list_all_markets(self):
            return self.markets

    monkeypatch.setattr(generate_pairs, "KalshiClient", lambda: Client([raw("kalshi", "K1", "KC vs BUF")]))
    monkeypatch.setattr(generate_pairs, "PMClient", lambda: Client([raw("polymarket", "P1", "Chiefs vs Bills")]))
    monkeypatch.setattr(generate_pairs, "LLM_Verifier", RecordingVerifier)

    import asyncio
    asyncio.run(generate_pairs.match())

    assert asked == [("K1", "P1")]


@pytest.mark.parametrize("question, expected", [
    ("Will the Republican party hold exactly 56 Senate seats in the 120th Congress?", (56.0, "eq")),
    ("Will the Democratic Party hold 52 seats in the 120th Congress?", (52.0, None)),
    ("Will Donald Trump visit 5 countries before 2027?", (5.0, None)),
    ("Will the Democrats win 246 seats?", (246.0, None)),
])
def test_count_style_thresholds_are_extracted(question, expected):
    import util.text_extraction as te
    assert expected in te.extract_numeric_thresholds(question)


def test_years_after_win_are_not_thresholds():
    import util.text_extraction as te
    assert te.extract_numeric_thresholds("Will Spain win 2026 World Cup?") == []


def test_exact_seat_count_is_not_paired_with_district_markets():
    gen = CandidatePairGenerator(nlp)
    assert gen.create_candidate_pair(
        "P1", "Will the Republican Party win the SC-03 House seat? - Sheri Biggs (R)",
        "K1", "Will the Republican party hold exactly 56 Senate seats in the 120th Congress?",
    ) is None


# ----------------------------------------------------------------------
# Deadline parsing robustness (found with 21k real markets)
# ----------------------------------------------------------------------
@pytest.mark.parametrize("question", [
    "Will Netflix, Inc. (NFLX) hit (HIGH) $85 in October? - ↑ $85",
    "Will Rocket Lab USA, Inc. (RKLB) hit (LOW) $60 in October? - ↓ $60",
])
def test_price_after_a_month_is_not_a_day(question):
    import util.text_extraction as te
    result = te.get_deadline(question)
    assert result is not None and result[1] == "10-01-2026"[:6] + str(__import__("datetime").date.today().year)


def test_price_that_looks_like_a_valid_day_is_still_not_a_day():
    import util.text_extraction as te
    result = te.get_deadline("Will Apple (AAPL) hit (HIGH) $15 in October? - ↑ $15")
    assert result[1].startswith("10-01-")


@pytest.mark.parametrize("question", [
    "Will it happen before February 30, 2026?",
    "Will it happen by April 31, 2026?",
])
def test_nonexistent_dates_give_no_deadline(question):
    import util.text_extraction as te
    assert te.get_deadline(question) is None


@pytest.mark.parametrize("question, expected", [
    ("Will it happen by October 15, 2026?", "10-15-2026"),
    ("Will it happen by Oct. 15th, 2026?", "10-15-2026"),
    ("Will GPT-5.6 launch by July,31 2026?", "07-31-2026"),
])
def test_real_day_numbers_are_still_parsed(question, expected):
    import util.text_extraction as te
    assert te.get_deadline(question)[1] == expected


def test_deadline_comparison_never_raises_on_bad_dates():
    gen = CandidatePairGenerator(nlp)
    assert gen.deadlines_match("by", "10-85-2026", "by", "10-01-2026") is False
