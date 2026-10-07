"""Second verification stage (full resolution rules), Ollama retries, pipeline wiring, report."""
import asyncio
import json
import sys
import types
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

import httpx
import pytest

ROOT_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT_DIR))

import generate_pairs
import main as main_module
import run_sample
import util.match_markets as match_markets
from util.match_markets import CandidatePair, LLM_Verifier


def make_pair(**overrides):
    values = dict(
        polymarket_id="P1", polymarket_question="Will Lamine Yamal win the 2026 Ballon d'Or?",
        pm_deadline=(None, None), pm_cands=[], pm_rest=[],
        kalshi_id="K1", kalshi_question="Will Yamal win the Ballon d'Or in 2026?",
        k_deadline=(None, None), k_cands=[], k_rest=[],
        pm_close_time=datetime(2026, 12, 31, 23, 59, tzinfo=timezone.utc),
        k_close_time=datetime(2027, 1, 2, tzinfo=timezone.utc),
        pm_rules="PM RULES: resolves Yes if Yamal is awarded the 2026 Ballon d'Or.",
        k_rules="KALSHI RULES: pays out if Lamine Yamal wins the men's Ballon d'Or for 2026.",
        pm_yes_label="", k_yes_label="Lamine Yamal",
        pm_outcomes=("Yes", "No"), k_outcomes=("Yes", "No"),
    )
    values.update(overrides)
    return CandidatePair(**values)


GOOD = {"same_resolution": True, "yes_aligned": True, "differences": [], "reason": "identical award"}


class Ollama:
    """Patches httpx.post; `replies` is consumed in order (dicts become JSON, Exceptions are raised)."""

    def __init__(self, monkeypatch, replies):
        self.replies = list(replies)
        self.payloads = []
        monkeypatch.setattr(match_markets, "_sleep", lambda seconds: None)
        monkeypatch.setattr(match_markets.httpx, "post", self.post)

    def post(self, url, json=None, timeout=None):
        self.payloads.append(json)
        reply = self.replies.pop(0) if len(self.replies) > 1 else self.replies[0]
        if isinstance(reply, Exception):
            raise reply

        class Response:
            def raise_for_status(self):
                pass

            def json(self):
                return {"response": reply if isinstance(reply, str) else __import__("json").dumps(reply)}

        return Response()


# ----------------------------------------------------------------------
# Prompt content
# ----------------------------------------------------------------------
def test_rules_prompt_contains_every_piece_of_information():
    prompt = LLM_Verifier().build_rules_prompt(make_pair(), polymarket_first=True)

    assert "PM RULES: resolves Yes if Yamal" in prompt
    assert "KALSHI RULES: pays out if Lamine Yamal" in prompt
    assert "YES means: Lamine Yamal" in prompt
    assert "YES means: the title as written" in prompt
    assert "outcomes: Yes / No" in prompt
    assert "2026-12-31 23:59" not in prompt and "closes:" not in prompt, (
        "platform close times are bookkeeping, not part of the bet; showing them invites false differences"
    )
    assert "Polymarket" in prompt and "Kalshi" in prompt


def test_rules_prompt_order_swaps():
    verifier = LLM_Verifier()
    pm_first = verifier.build_rules_prompt(make_pair(), polymarket_first=True)
    k_first = verifier.build_rules_prompt(make_pair(), polymarket_first=False)

    assert pm_first.index("MARKET A (Polymarket)") < pm_first.index("MARKET B (Kalshi)")
    assert k_first.index("MARKET A (Kalshi)") < k_first.index("MARKET B (Polymarket)")


def test_rules_prompt_truncates_very_long_rules_and_marks_missing_ones():
    long_rules = "x" * (match_markets.RULES_CHAR_LIMIT + 500)
    prompt = LLM_Verifier().build_rules_prompt(make_pair(pm_rules=long_rules, k_rules=""), True)

    assert "[...truncated]" in prompt
    assert "x" * (match_markets.RULES_CHAR_LIMIT + 1) not in prompt
    assert "(not provided)" in prompt


# ----------------------------------------------------------------------
# verify_with_rules
# ----------------------------------------------------------------------
def test_stage2_passes_only_when_both_orders_agree(monkeypatch):
    ollama = Ollama(monkeypatch, [GOOD, GOOD])
    verifier = LLM_Verifier()
    pair = make_pair()

    assert verifier.verify_with_rules(pair) is True
    assert len(ollama.payloads) == 2
    assert verifier.call_outcomes["stage2_confirmed"] == 1
    assert pair.stage2_reasons == ["identical award", "identical award"]


def test_stage2_asks_in_both_orders_with_the_strict_prompt(monkeypatch):
    ollama = Ollama(monkeypatch, [GOOD, GOOD])
    LLM_Verifier().verify_with_rules(make_pair())

    first, second = ollama.payloads
    assert first["prompt"].index("MARKET A (Polymarket)") < first["prompt"].index("MARKET B (Kalshi)")
    assert second["prompt"].index("MARKET A (Kalshi)") < second["prompt"].index("MARKET B (Polymarket)")
    for payload in ollama.payloads:
        assert payload["system"] == match_markets.RULES_SYSTEM_PROMPT
        assert payload["format"] == "json"
        assert payload["options"] == {"num_ctx": 8192, "temperature": 0.0}


@pytest.mark.parametrize("second", [
    {"same_resolution": False, "yes_aligned": True, "differences": ["different deadline"], "reason": "r"},
    {"same_resolution": True, "yes_aligned": False, "differences": [], "reason": "opposite sides"},
    {"same_resolution": True, "yes_aligned": True, "differences": ["resolves on a different source"], "reason": "r"},
])
def test_stage2_rejects_if_either_order_disagrees(monkeypatch, second):
    Ollama(monkeypatch, [GOOD, second])
    verifier = LLM_Verifier()

    assert verifier.verify_with_rules(make_pair()) is False
    assert verifier.call_outcomes["stage2_rejected"] == 1


def test_stage2_rejects_when_first_order_disagrees_even_if_second_agrees(monkeypatch):
    bad = {"same_resolution": False, "yes_aligned": True, "differences": [], "reason": "r"}
    Ollama(monkeypatch, [bad, GOOD])
    assert LLM_Verifier().verify_with_rules(make_pair()) is False


def test_stage2_blank_differences_do_not_count(monkeypatch):
    Ollama(monkeypatch, [dict(GOOD, differences=["", "  "])])
    assert LLM_Verifier().verify_with_rules(make_pair()) is True


@pytest.mark.parametrize("reply", [
    "not json",
    {"same_resolution": "true", "yes_aligned": True, "differences": [], "reason": "r"},
    {"same_resolution": True, "yes_aligned": 1, "differences": [], "reason": "r"},
    {"same_resolution": True, "yes_aligned": True, "reason": "r"},
    {"same_resolution": True, "yes_aligned": True, "differences": "none", "reason": "r"},
    {"same_resolution": True, "yes_aligned": True, "differences": [], "reason": None},
])
def test_stage2_invalid_replies_give_no_verdict(monkeypatch, reply):
    Ollama(monkeypatch, [reply])
    verifier = LLM_Verifier()

    assert verifier.verify_with_rules(make_pair()) is None
    assert verifier.call_outcomes["stage2_invalid"] == 1
    assert verifier.call_outcomes["stage2_confirmed"] == 0


def test_stage2_request_failure_gives_no_verdict(monkeypatch):
    Ollama(monkeypatch, [httpx.ConnectError("down")])
    verifier = LLM_Verifier()

    assert verifier.verify_with_rules(make_pair()) is None
    assert verifier.call_outcomes["stage2_failed"] == 1


# ----------------------------------------------------------------------
# Ollama retries and stage 1 reasons
# ----------------------------------------------------------------------
def test_transient_ollama_failure_is_retried(monkeypatch):
    ollama = Ollama(monkeypatch, [httpx.ReadTimeout("slow"), {"match": True, "reason": "same award"}])
    verifier = LLM_Verifier()

    assert verifier.llm_check_pair(make_pair()) is True
    assert len(ollama.payloads) == 2
    assert verifier.last_reason == "same award"
    assert verifier.call_outcomes["request_failure"] == 0


def test_persistent_ollama_failure_counts_once_after_all_attempts(monkeypatch):
    ollama = Ollama(monkeypatch, [httpx.ConnectError("down")])
    verifier = LLM_Verifier()

    assert verifier.llm_check_pair(make_pair()) is None
    assert len(ollama.payloads) == match_markets.OLLAMA_ATTEMPTS
    assert verifier.call_outcomes["request_failure"] == 1


def test_retry_backoff_grows(monkeypatch):
    delays = []
    Ollama(monkeypatch, [httpx.ConnectError("down")])
    monkeypatch.setattr(match_markets, "_sleep", delays.append)
    LLM_Verifier().llm_check_pair(make_pair())

    assert delays == sorted(delays) and len(delays) == match_markets.OLLAMA_ATTEMPTS - 1


def test_stage1_reason_is_cleared_between_calls(monkeypatch):
    Ollama(monkeypatch, [{"match": True, "reason": "first"}, {"match": False}])
    verifier = LLM_Verifier()

    verifier.llm_check_pair(make_pair())
    assert verifier.last_reason == "first"
    verifier.llm_check_pair(make_pair())
    assert verifier.last_reason is None


# ----------------------------------------------------------------------
# Pipeline wiring
# ----------------------------------------------------------------------
def raw(platform, market_id, question):
    return types.SimpleNamespace(
        platform=platform, market_id=market_id, question=question, match_key=question, url="",
        close_time=None, rules=f"{platform} rules", yes_label="", outcomes=("Yes", "No"),
    )


class Client:
    def __init__(self, markets, complete=True):
        self.markets = markets
        self.complete = complete

    async def list_all_markets(self):
        return self.markets


def run_match(monkeypatch, verifier, kalshi, pm, k_complete=True, pm_complete=True):
    monkeypatch.setattr(generate_pairs, "KalshiClient", lambda: Client(kalshi, k_complete))
    monkeypatch.setattr(generate_pairs, "PMClient", lambda: Client(pm, pm_complete))
    monkeypatch.setattr(generate_pairs, "LLM_Verifier", lambda: verifier)
    return asyncio.run(generate_pairs.match())


class ScriptedVerifier:
    def __init__(self, stage1=True, stage2=True):
        self.call_outcomes = Counter()
        self.last_reason = "stage one says so"
        self.stage1, self.stage2 = stage1, stage2
        self.stage1_calls, self.stage2_calls = [], []

    def llm_check_pair(self, pair):
        self.stage1_calls.append((pair.kalshi_id, pair.polymarket_id))
        return self.stage1

    def verify_with_rules(self, pair):
        self.stage2_calls.append((pair.kalshi_id, pair.polymarket_id))
        pair.stage2_reasons = ["rules agree"]
        return self.stage2


KALSHI = [raw("kalshi", "K1", "KC vs BUF")]
PM = [raw("polymarket", "P1", "Chiefs vs Bills")]


def test_pair_is_confirmed_only_after_both_stages(monkeypatch):
    verifier = ScriptedVerifier(stage1=True, stage2=True)
    result = run_match(monkeypatch, verifier, KALSHI, PM)

    assert [(p.kalshi_id, p.polymarket_id) for p in result.confirmed] == [("K1", "P1")]
    assert result.confirmed[0].stage1_reason == "stage one says so"
    assert result.confirmed[0].stage2_reasons == ["rules agree"]


def test_stage2_rejection_blocks_the_match_and_is_remembered(monkeypatch):
    verifier = ScriptedVerifier(stage1=True, stage2=False)
    result = run_match(monkeypatch, verifier, KALSHI, PM)

    assert result.confirmed == []
    assert verifier.stage1_calls == [("K1", "P1")], "a stage-2 rejection must not be re-asked in the second pass"
    assert verifier.stage2_calls == [("K1", "P1")]


def test_stage2_without_verdict_is_not_a_match_and_not_cached(monkeypatch):
    verifier = ScriptedVerifier(stage1=True, stage2=None)
    result = run_match(monkeypatch, verifier, KALSHI, PM)

    assert result.confirmed == []
    assert len(verifier.stage1_calls) == 2, "an inconclusive pair may be retried by the second pass"


def test_stage2_not_run_when_stage1_rejects(monkeypatch):
    verifier = ScriptedVerifier(stage1=False)
    run_match(monkeypatch, verifier, KALSHI, PM)
    assert verifier.stage2_calls == []


def test_rejected_candidate_does_not_stop_the_search_for_another(monkeypatch):
    class PickySecond(ScriptedVerifier):
        def verify_with_rules(self, pair):
            super().verify_with_rules(pair)
            return pair.polymarket_id == "P2"

    pm = [raw("polymarket", "P1", "Chiefs vs Bills"), raw("polymarket", "P2", "Bills vs Chiefs: winner?")]
    verifier = PickySecond()
    result = run_match(monkeypatch, verifier, KALSHI, pm)

    assert [(p.kalshi_id, p.polymarket_id) for p in result.confirmed] == [("K1", "P2")]


def test_candidate_pair_carries_the_published_information(monkeypatch):
    verifier = ScriptedVerifier()
    result = run_match(monkeypatch, verifier, KALSHI, PM)
    pair = result.confirmed[0]

    assert pair.k_rules == "kalshi rules" and pair.pm_rules == "polymarket rules"
    assert pair.pm_outcomes == ("Yes", "No")


def test_partial_market_lists_are_flagged(monkeypatch):
    result = run_match(monkeypatch, ScriptedVerifier(stage1=False), KALSHI, PM, pm_complete=False)

    assert result.pm_complete is False and result.kalshi_complete is True
    report = main_module.format_report(result)
    assert "PARTIAL" in report and "polymarket" in report


def test_complete_lists_show_no_warning(monkeypatch):
    result = run_match(monkeypatch, ScriptedVerifier(stage1=False), KALSHI, PM)
    assert "PARTIAL" not in main_module.format_report(result)


# ----------------------------------------------------------------------
# Report and cache
# ----------------------------------------------------------------------
def test_report_shows_reasons_and_stage2_counts(monkeypatch):
    verifier = ScriptedVerifier()
    verifier.call_outcomes.update({"stage2_confirmed": 3, "stage2_rejected": 2})
    result = run_match(monkeypatch, verifier, KALSHI, PM)
    report = main_module.format_report(result)

    assert "stage 1: stage one says so" in report
    assert "stage 2: rules agree" in report
    assert "stage2_rejected" in report


def test_report_json_includes_audit_fields(tmp_path, monkeypatch):
    result = run_match(monkeypatch, ScriptedVerifier(), KALSHI, PM)
    data = json.loads(Path(main_module.save_report(result, directory=str(tmp_path))).read_text())

    pair = data["pairs"][0]
    assert pair["stage1_reason"] == "stage one says so"
    assert pair["stage2_reasons"] == ["rules agree"]
    assert data["summary"]["pm_complete"] is True


def test_market_cache_is_discarded_when_the_market_layout_changed(tmp_path, monkeypatch):
    import pickle

    path = tmp_path / "cache.pkl"
    path.write_bytes(pickle.dumps({"_layout": ["old", "fields"], "kalshi": ["stale"], "pm": ["stale"]}))
    downloads = []

    class Fresh:
        complete = True

        async def list_all_markets(self):
            downloads.append(1)
            return ["fresh"]

    monkeypatch.setattr(generate_pairs, "KalshiClient", Fresh)
    monkeypatch.setattr(generate_pairs, "PMClient", Fresh)
    run_sample.install_market_cache(str(path), refresh=False)

    assert asyncio.run(generate_pairs.KalshiClient().list_all_markets()) == ["fresh"]
    assert downloads == [1]


def test_partial_downloads_are_never_cached(tmp_path, monkeypatch):
    class Flaky:
        complete = False

        async def list_all_markets(self):
            return ["partial"]

    path = tmp_path / "cache.pkl"
    monkeypatch.setattr(generate_pairs, "KalshiClient", Flaky)
    monkeypatch.setattr(generate_pairs, "PMClient", Flaky)
    run_sample.install_market_cache(str(path), refresh=False)

    client = generate_pairs.KalshiClient()
    assert asyncio.run(client.list_all_markets()) == ["partial"]
    assert client.complete is False
    assert not path.exists()
