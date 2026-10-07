"""Persistent verdict cache: storage, keying, stage 1 / stage 2 reuse, pipeline reruns."""
import asyncio
import json
import sys
import types
from pathlib import Path

import pytest

ROOT_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT_DIR))

import generate_pairs
import main as main_module
import run_sample
import util.match_markets as match_markets
import util.verdict_cache as verdict_cache
from util.match_markets import LLM_Verifier
from test_stage2 import GOOD, Ollama, make_pair


@pytest.fixture(autouse=True)
def shared_cache_off(monkeypatch):
    """Every test starts with the shared cache off and restores it afterwards."""
    monkeypatch.setattr(verdict_cache, "ACTIVE", None)
    monkeypatch.setattr(match_markets, "_sleep", lambda seconds: None)


def cache_at(tmp_path, name="verdicts.jsonl"):
    return verdict_cache.VerdictCache(str(tmp_path / name))


# ----------------------------------------------------------------------
# Storage
# ----------------------------------------------------------------------
def test_key_is_stable_and_sensitive_to_every_part():
    base = verdict_cache.make_key("stage1", {"prompt": "a", "system": "s"})
    assert base == verdict_cache.make_key("stage1", {"system": "s", "prompt": "a"}), "dict order must not matter"
    assert base != verdict_cache.make_key("stage1", {"prompt": "b", "system": "s"})
    assert base != verdict_cache.make_key("stage2", {"prompt": "a", "system": "s"})


def test_verdicts_survive_a_restart(tmp_path):
    cache = cache_at(tmp_path)
    cache.put("k1", stage=1, kalshi_id="K", polymarket_id="P", verdict=True, reasons=["same"])
    cache.put("k2", stage=2, kalshi_id="K", polymarket_id="P", verdict=False, reasons=["a", "b"], details={"x": 1})

    reloaded = cache_at(tmp_path)
    assert len(reloaded) == 2
    assert reloaded.get("k1")["verdict"] is True and reloaded.get("k1")["reasons"] == ["same"]
    assert reloaded.get("k2")["verdict"] is False and reloaded.get("k2")["details"] == {"x": 1}


def test_unreadable_and_non_boolean_lines_are_skipped(tmp_path):
    path = tmp_path / "verdicts.jsonl"
    good = json.dumps({"key": "ok", "stage": 1, "verdict": True, "reasons": []})
    path.write_text("\n".join([
        good, "not json", '{"key": "nobool", "stage": 1, "verdict": "true"}', '{"stage": 1, "verdict": true}', "",
    ]))

    cache = verdict_cache.VerdictCache(str(path))
    assert len(cache) == 1 and cache.get("ok") is not None


def test_only_definitive_verdicts_are_stored(tmp_path):
    cache = cache_at(tmp_path)
    for bad in (None, "true", 1):
        cache.put("k", stage=1, kalshi_id="K", polymarket_id="P", verdict=bad, reasons=[])
    assert len(cache) == 0
    assert not (tmp_path / "verdicts.jsonl").exists()


def test_a_later_record_for_the_same_key_wins(tmp_path):
    cache = cache_at(tmp_path)
    cache.put("k", stage=1, kalshi_id="K", polymarket_id="P", verdict=True, reasons=[])
    cache.put("k", stage=1, kalshi_id="K", polymarket_id="P", verdict=False, reasons=[])
    assert cache_at(tmp_path).get("k")["verdict"] is False


def test_records_can_be_filtered_by_stage(tmp_path):
    cache = cache_at(tmp_path)
    cache.put("a", stage=1, kalshi_id="K", polymarket_id="P", verdict=True, reasons=[])
    cache.put("b", stage=2, kalshi_id="K", polymarket_id="P", verdict=True, reasons=[])
    assert [r["key"] for r in cache.records(stage=2)] == ["b"]
    assert len(cache.records()) == 2


def test_cache_creates_missing_directories(tmp_path):
    cache = verdict_cache.VerdictCache(str(tmp_path / "nested" / "dir" / "v.jsonl"))
    cache.put("k", stage=1, kalshi_id="K", polymarket_id="P", verdict=True, reasons=[])
    assert (tmp_path / "nested" / "dir" / "v.jsonl").exists()


def test_shared_cache_is_off_by_default_and_switchable(tmp_path):
    assert LLM_Verifier().cache is None

    verdict_cache.use(str(tmp_path / "v.jsonl"))
    assert LLM_Verifier().cache is not None
    assert LLM_Verifier(cache=None).cache is None, "an explicit None always means off"

    verdict_cache.use(None)
    assert LLM_Verifier().cache is None


# ----------------------------------------------------------------------
# Stage 1
# ----------------------------------------------------------------------
def test_stage1_answer_is_reused_without_calling_ollama(monkeypatch, tmp_path):
    ollama = Ollama(monkeypatch, [{"match": True, "reason": "same award"}])
    first = LLM_Verifier(cache=cache_at(tmp_path))

    assert first.llm_check_pair(make_pair()) is True
    assert len(ollama.payloads) == 1

    second = LLM_Verifier(cache=cache_at(tmp_path))  # fresh load from disk
    assert second.llm_check_pair(make_pair()) is True
    assert len(ollama.payloads) == 1, "no second model call"
    assert second.last_reason == "same award"
    assert second.cache_hits["stage1"] == 1
    assert sum(second.call_outcomes.values()) == 0, "cache hits are not LLM calls"


def test_false_verdicts_are_cached_too(monkeypatch, tmp_path):
    ollama = Ollama(monkeypatch, [{"match": False, "reason": "different"}])
    LLM_Verifier(cache=cache_at(tmp_path)).llm_check_pair(make_pair())

    second = LLM_Verifier(cache=cache_at(tmp_path))
    assert second.llm_check_pair(make_pair()) is False
    assert len(ollama.payloads) == 1


@pytest.mark.parametrize("reply", [{"match": "true", "reason": "r"}, {"reason": "no verdict"}, "garbage"])
def test_invalid_replies_are_never_cached(monkeypatch, tmp_path, reply):
    ollama = Ollama(monkeypatch, [reply])
    verifier = LLM_Verifier(cache=cache_at(tmp_path))

    assert verifier.llm_check_pair(make_pair()) is None
    assert verifier.llm_check_pair(make_pair()) is None
    assert len(ollama.payloads) == 2, "the pair is asked again, not served from the cache"
    assert len(verifier.cache) == 0


def test_request_failures_are_never_cached(monkeypatch, tmp_path):
    import httpx
    ollama = Ollama(monkeypatch, [httpx.ConnectError("down")])
    verifier = LLM_Verifier(cache=cache_at(tmp_path))

    assert verifier.llm_check_pair(make_pair()) is None
    assert len(verifier.cache) == 0


def test_changing_the_system_prompt_invalidates_the_verdict(monkeypatch, tmp_path):
    ollama = Ollama(monkeypatch, [{"match": True, "reason": "r"}])
    LLM_Verifier(cache=cache_at(tmp_path)).llm_check_pair(make_pair())

    monkeypatch.setattr(match_markets, "VERIFIER_SYSTEM_PROMPT", "a different set of rules")
    fresh = LLM_Verifier(cache=cache_at(tmp_path))
    fresh.llm_check_pair(make_pair())

    assert len(ollama.payloads) == 2
    assert fresh.cache_hits["stage1"] == 0


def test_changing_the_questions_or_labels_invalidates_the_verdict(monkeypatch, tmp_path):
    ollama = Ollama(monkeypatch, [{"match": True, "reason": "r"}])
    verifier = LLM_Verifier(cache=cache_at(tmp_path))

    verifier.llm_check_pair(make_pair())
    verifier.llm_check_pair(make_pair(kalshi_question="A different question entirely"))
    verifier.llm_check_pair(make_pair(k_yes_label="Someone Else"))

    assert len(ollama.payloads) == 3


def test_changing_the_model_invalidates_the_verdict(monkeypatch, tmp_path):
    ollama = Ollama(monkeypatch, [{"match": True, "reason": "r"}])
    LLM_Verifier(cache=cache_at(tmp_path)).llm_check_pair(make_pair())

    monkeypatch.setattr(match_markets, "OLLAMA_MODEL", "some-other-model")
    LLM_Verifier(cache=cache_at(tmp_path)).llm_check_pair(make_pair())

    assert len(ollama.payloads) == 2


def test_has_cached_stage1_reflects_the_store(monkeypatch, tmp_path):
    Ollama(monkeypatch, [{"match": True, "reason": "r"}])
    verifier = LLM_Verifier(cache=cache_at(tmp_path))

    assert verifier.has_cached_stage1(make_pair()) is False
    verifier.llm_check_pair(make_pair())
    assert verifier.has_cached_stage1(make_pair()) is True
    assert LLM_Verifier(cache=None).has_cached_stage1(make_pair()) is False


# ----------------------------------------------------------------------
# Stage 2
# ----------------------------------------------------------------------
def test_stage2_verdict_and_reasons_are_reused(monkeypatch, tmp_path):
    ollama = Ollama(monkeypatch, [GOOD, GOOD])
    assert LLM_Verifier(cache=cache_at(tmp_path)).verify_with_rules(make_pair()) is True
    assert len(ollama.payloads) == 2

    second = LLM_Verifier(cache=cache_at(tmp_path))
    pair = make_pair()
    assert second.verify_with_rules(pair) is True
    assert len(ollama.payloads) == 2, "no further model calls"
    assert pair.stage2_reasons == ["identical award", "identical award"]
    assert second.cache_hits["stage2"] == 1


def test_stage2_rejections_are_cached_with_the_differences(monkeypatch, tmp_path):
    bad = {"same_resolution": True, "yes_aligned": True, "differences": ["exact value vs bucket"], "reason": "bucket"}
    ollama = Ollama(monkeypatch, [GOOD, bad])
    LLM_Verifier(cache=cache_at(tmp_path)).verify_with_rules(make_pair())

    reloaded = cache_at(tmp_path)
    record = reloaded.records(stage=2)[0]
    assert record["verdict"] is False
    assert record["details"]["differences"] == [[], ["other: exact value vs bucket"]]
    assert record["details"]["kalshi_question"] and record["details"]["polymarket_question"]

    assert LLM_Verifier(cache=reloaded).verify_with_rules(make_pair()) is False
    assert len(ollama.payloads) == 2


def test_stage2_incomplete_checks_are_not_cached(monkeypatch, tmp_path):
    Ollama(monkeypatch, ["garbage"])
    verifier = LLM_Verifier(cache=cache_at(tmp_path))

    assert verifier.verify_with_rules(make_pair()) is None
    assert len(verifier.cache) == 0


def test_changing_the_rules_text_invalidates_the_stage2_verdict(monkeypatch, tmp_path):
    ollama = Ollama(monkeypatch, [GOOD, GOOD])
    LLM_Verifier(cache=cache_at(tmp_path)).verify_with_rules(make_pair())
    assert len(ollama.payloads) == 2

    LLM_Verifier(cache=cache_at(tmp_path)).verify_with_rules(make_pair(pm_rules="Completely different rules."))
    assert len(ollama.payloads) == 4


def test_changing_the_stage2_prompt_invalidates_the_verdict(monkeypatch, tmp_path):
    ollama = Ollama(monkeypatch, [GOOD, GOOD])
    LLM_Verifier(cache=cache_at(tmp_path)).verify_with_rules(make_pair())

    monkeypatch.setattr(match_markets, "RULES_SYSTEM_PROMPT", "stricter rules")
    LLM_Verifier(cache=cache_at(tmp_path)).verify_with_rules(make_pair())

    assert len(ollama.payloads) == 4


# ----------------------------------------------------------------------
# Whole pipeline: a rerun asks the model nothing
# ----------------------------------------------------------------------
def raw(platform, market_id, question):
    return types.SimpleNamespace(
        platform=platform, market_id=market_id, question=question, match_key=question, url="",
        close_time=None, rules=f"{platform} rules", yes_label="", outcomes=("Yes", "No"),
    )


class Client:
    def __init__(self, markets):
        self.markets, self.complete = markets, True

    async def list_all_markets(self):
        return self.markets


def run_with_cache(monkeypatch, tmp_path, calls):
    """Run match() with the real verifier, a scripted Ollama and the cache at tmp_path."""
    def fake_post(url, json=None, timeout=None):
        calls.append(json["system"] == match_markets.RULES_SYSTEM_PROMPT)

        class Response:
            def raise_for_status(self):
                pass

            def json(self):
                if json["system"] == match_markets.RULES_SYSTEM_PROMPT:
                    return {"response": __import__("json").dumps(GOOD)}
                return {"response": '{"match": true, "reason": "same game"}'}

        return Response()

    monkeypatch.setattr(match_markets.httpx, "post", fake_post)
    monkeypatch.setattr(generate_pairs, "KalshiClient", lambda: Client([raw("kalshi", "K1", "KC vs BUF")]))
    monkeypatch.setattr(generate_pairs, "PMClient", lambda: Client([raw("polymarket", "P1", "Chiefs vs Bills")]))

    cache = cache_at(tmp_path)
    monkeypatch.setattr(generate_pairs, "LLM_Verifier", lambda: LLM_Verifier(cache=cache))
    return asyncio.run(generate_pairs.match())


def test_second_run_makes_no_model_calls_and_finds_the_same_pairs(monkeypatch, tmp_path):
    first_calls, second_calls = [], []

    first = run_with_cache(monkeypatch, tmp_path, first_calls)
    second = run_with_cache(monkeypatch, tmp_path, second_calls)

    assert len(first_calls) == 3, "one stage-1 call and two stage-2 calls (both orders)"
    assert second_calls == [], "everything is served from the cache"
    assert [(p.kalshi_id, p.polymarket_id) for p in second.confirmed] == [(p.kalshi_id, p.polymarket_id) for p in first.confirmed]
    assert second.cache_hits == {"stage1": 1, "stage2": 1}
    assert first.cache_hits == {}
    assert second.confirmed[0].stage1_reason == "same game"
    assert second.confirmed[0].stage2_reasons == ["identical award", "identical award"]
    assert second.llm_calls == 0


def test_report_mentions_cache_hits_only_when_there_were_some(monkeypatch, tmp_path):
    first = run_with_cache(monkeypatch, tmp_path, [])
    second = run_with_cache(monkeypatch, tmp_path, [])

    assert "verdict cache" not in main_module.format_report(first)
    assert "Served from verdict cache  stage 1: 1   stage 2: 1" in main_module.format_report(second)


# ----------------------------------------------------------------------
# run_sample integration
# ----------------------------------------------------------------------
def test_cached_pairs_do_not_count_against_max_llm_or_timing(monkeypatch, tmp_path):
    verdict_cache.use(str(tmp_path / "v.jsonl"))
    verifier = run_sample.InstrumentedVerifier(dry_run=True, max_calls=1)

    cached_pair = make_pair(polymarket_id="P-cached")
    verifier.cache.put(verifier._stage1_key(cached_pair), stage=1, kalshi_id="K1",
                       polymarket_id="P-cached", verdict=True, reasons=["x"])

    verdicts = [
        verifier.llm_check_pair(cached_pair),
        verifier.llm_check_pair(make_pair(polymarket_id="P-new", polymarket_question="another question")),
        verifier.llm_check_pair(make_pair(polymarket_id="P-skip", polymarket_question="yet another question")),
    ]

    assert verdicts == [False, False, None], "dry run answers False; the third pair exceeds --max-llm 1"
    assert verifier.dry_run_cached == 1
    assert verifier.skipped == 1


def test_real_run_timing_ignores_cache_hits(monkeypatch, tmp_path):
    verdict_cache.use(str(tmp_path / "v.jsonl"))
    ollama = Ollama(monkeypatch, [{"match": True, "reason": "r"}])
    verifier = run_sample.InstrumentedVerifier()

    verifier.llm_check_pair(make_pair())
    verifier.llm_check_pair(make_pair())  # served from the cache

    assert len(ollama.payloads) == 1
    assert verifier.stage1_calls == 1
    assert verifier.cache_hits["stage1"] == 1


def test_stage2_cache_hits_are_not_timed_but_rejections_are_still_collected(monkeypatch, tmp_path):
    verdict_cache.use(str(tmp_path / "v.jsonl"))
    bad = {"same_resolution": False, "yes_aligned": True, "differences": ["different date"], "reason": "dates differ"}
    Ollama(monkeypatch, [bad])
    verifier = run_sample.InstrumentedVerifier()

    assert verifier.verify_with_rules(make_pair()) is False
    assert verifier.stage2_calls == 1

    assert verifier.verify_with_rules(make_pair()) is False  # from the cache
    assert verifier.stage2_calls == 1
    assert len(verifier.stage2_rejected) == 2


def test_dry_run_projection_excludes_cached_pairs(tmp_path, monkeypatch, capsys):
    timing = tmp_path / "timing.json"
    timing.write_text(json.dumps({"stage1_seconds_per_pair": 10.0, "stage2_seconds_per_pair": 20.0, "stage1_approval_rate": 0.5}))
    monkeypatch.setattr(run_sample, "TIMING_PATH", str(timing))

    verifier = run_sample.InstrumentedVerifier(dry_run=True)
    verifier.dry_run_cached = 400
    run_sample.print_timing_section(verifier, pairs_total=1000, confirmed=0)
    out = capsys.readouterr().out

    assert "400 already have cached verdicts, so 600 need the model" in out
    assert "stage 1: 1h 40m" in out, "600 pairs x 10s"
    assert "stage 2: 1h 40m" in out, "600 x 50% x 20s"


def test_review_lists_stage2_rejections_from_the_cache(tmp_path):
    cache = cache_at(tmp_path)
    cache.put("a", stage=2, kalshi_id="K1", polymarket_id="P1", verdict=False, reasons=["bucket vs exact"],
              details={"kalshi_question": "Chile cut 1-25bps", "polymarket_question": "Chile cut 25 bps",
                       "differences": [["range vs exact"], []]})
    cache.put("b", stage=2, kalshi_id="K2", polymarket_id="P2", verdict=True, reasons=["same"],
              details={"kalshi_question": "ok", "polymarket_question": "ok"})
    cache.put("c", stage=1, kalshi_id="K3", polymarket_id="P3", verdict=False, reasons=["stage one"])

    text = run_sample.format_cached_rejections(str(tmp_path / "verdicts.jsonl"))

    assert "1 rejected, 1 confirmed (of 2 checked)" in text
    assert "Chile cut 1-25bps" in text and "bucket vs exact" in text and "difference: range vs exact" in text
    assert "K2" not in text and "K3" not in text
