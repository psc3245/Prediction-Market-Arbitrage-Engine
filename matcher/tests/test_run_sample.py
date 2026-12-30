"""run_sample.py tooling: instrumented verifier, timing projections, rejection review, report diff, market cache."""
import asyncio
import json
import pickle
import types
from pathlib import Path

import httpx
import pytest

import generate_pairs
import run_sample
import util.verdict_cache as verdict_cache
from helpers import Ollama, make_pair


def numbered_pair(i):
    return make_pair(polymarket_id=f"P{i}", polymarket_question=f"question {i}")


# ----------------------------------------------------------------------
# Dry run and --max-llm
# ----------------------------------------------------------------------
def test_dry_run_verifier_never_calls_ollama_and_records_pairs(monkeypatch):
    def boom(*a, **k):
        raise AssertionError("dry run must not call Ollama")

    monkeypatch.setattr(httpx, "post", boom)
    verifier = run_sample.InstrumentedVerifier(dry_run=True)

    assert verifier.llm_check_pair(make_pair()) is False
    assert verifier.call_outcomes["dry_run"] == 1
    assert len(verifier.records) == 1


def test_max_llm_cap_returns_no_verdict_and_counts_skips():
    verifier = run_sample.InstrumentedVerifier(dry_run=True, max_calls=2)
    verdicts = [verifier.llm_check_pair(numbered_pair(i)) for i in range(4)]

    assert verdicts == [False, False, None, None]
    assert verifier.skipped == 2
    assert sum(verifier.call_outcomes.values()) == 2


def test_cached_pairs_do_not_count_against_max_llm(tmp_path):
    verdict_cache.use(str(tmp_path / "v.jsonl"))
    verifier = run_sample.InstrumentedVerifier(dry_run=True, max_calls=1)
    cached = numbered_pair("cached")
    verifier.cache.put(verifier._stage1_key(cached), stage=1, kalshi_id="K1", polymarket_id="Pcached", verdict=True, reasons=["x"])

    verdicts = [verifier.llm_check_pair(cached), verifier.llm_check_pair(numbered_pair(1)), verifier.llm_check_pair(numbered_pair(2))]

    assert verdicts == [False, False, None], "dry run answers False; the third pair exceeds --max-llm 1"
    assert verifier.dry_run_cached == 1 and verifier.skipped == 1


# ----------------------------------------------------------------------
# Timing
# ----------------------------------------------------------------------
def test_verifier_measures_time_per_stage_and_ignores_cache_hits(monkeypatch, tmp_path):
    verdict_cache.use(str(tmp_path / "v.jsonl"))
    ollama = Ollama(monkeypatch, [{"match": True, "reason": "r"}])
    verifier = run_sample.InstrumentedVerifier()

    verifier.llm_check_pair(make_pair())
    verifier.llm_check_pair(make_pair())  # served from the cache

    assert len(ollama.payloads) == 1
    assert verifier.stage1_calls == 1 and verifier.cache_hits["stage1"] == 1
    assert verifier.stage1_seconds >= 0


def test_stage2_cache_hits_are_not_timed_but_rejections_are_still_collected(monkeypatch, tmp_path):
    verdict_cache.use(str(tmp_path / "v.jsonl"))
    Ollama(monkeypatch, [{"same_resolution": False, "yes_aligned": True, "differences": ["different date"], "reason": "dates differ"}])
    verifier = run_sample.InstrumentedVerifier()

    assert verifier.verify_with_rules(make_pair()) is False
    assert verifier.stage2_calls == 1
    assert verifier.verify_with_rules(make_pair()) is False  # from the cache
    assert verifier.stage2_calls == 1
    assert len(verifier.stage2_rejected) == 2


def test_timing_is_saved_only_after_enough_calls(tmp_path, monkeypatch):
    monkeypatch.setattr(run_sample, "TIMING_PATH", str(tmp_path / "timing.json"))
    verifier = run_sample.InstrumentedVerifier()

    verifier.stage1_calls, verifier.stage1_seconds = 3, 30.0
    run_sample.save_timing(verifier)
    assert not (tmp_path / "timing.json").exists()

    verifier.stage1_calls, verifier.stage1_seconds = 20, 160.0
    verifier.stage2_calls, verifier.stage2_seconds = 2, 50.0
    verifier.call_outcomes["match_True"] = 5
    run_sample.save_timing(verifier)
    assert json.loads((tmp_path / "timing.json").read_text()) == {
        "stage1_seconds_per_pair": 8.0,
        "stage1_approval_rate": 0.25,
        "stage2_seconds_per_pair": 25.0,
    }


def test_dry_run_projects_full_run_time_from_measured_speed(tmp_path, monkeypatch, capsys):
    path = tmp_path / "timing.json"
    path.write_text(json.dumps({"stage1_seconds_per_pair": 8.0, "stage2_seconds_per_pair": 25.0, "stage1_approval_rate": 0.25}))
    monkeypatch.setattr(run_sample, "TIMING_PATH", str(path))

    run_sample.print_timing_section(run_sample.InstrumentedVerifier(dry_run=True), pairs_total=3600, confirmed=0)
    out = capsys.readouterr().out

    assert "8.0s per stage-1 pair" in out and "25% of stage-1 pairs go on to stage 2" in out
    assert "stage 1: 8h 00m" in out, "3600 pairs x 8s"
    assert "stage 2: 6h 15m" in out, "3600 pairs x 25% x 25s"
    assert "total: 14h 15m" in out


def test_dry_run_projection_excludes_cached_pairs(tmp_path, monkeypatch, capsys):
    path = tmp_path / "timing.json"
    path.write_text(json.dumps({"stage1_seconds_per_pair": 10.0, "stage2_seconds_per_pair": 20.0, "stage1_approval_rate": 0.5}))
    monkeypatch.setattr(run_sample, "TIMING_PATH", str(path))

    verifier = run_sample.InstrumentedVerifier(dry_run=True)
    verifier.dry_run_cached = 400
    run_sample.print_timing_section(verifier, pairs_total=1000, confirmed=0)
    out = capsys.readouterr().out

    assert "400 already have cached verdicts, so 600 need the model" in out
    assert "stage 1: 1h 40m" in out, "600 pairs x 10s"
    assert "stage 2: 1h 40m" in out, "600 x 50% x 20s"


def test_dry_run_without_measurements_explains_how_to_get_them(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(run_sample, "TIMING_PATH", str(tmp_path / "missing.json"))
    run_sample.print_timing_section(run_sample.InstrumentedVerifier(dry_run=True), pairs_total=100, confirmed=0)
    assert "--max-llm 20" in capsys.readouterr().out


def test_real_run_timing_section_reports_speed_and_notes_a_cut_short_run(capsys):
    verifier = run_sample.InstrumentedVerifier()
    verifier.stage1_calls, verifier.stage1_seconds = 50, 400.0
    verifier.stage2_calls, verifier.stage2_seconds = 2, 60.0

    run_sample.print_timing_section(verifier, pairs_total=3000, confirmed=2)
    out = capsys.readouterr().out
    assert "8.0s per pair" in out and "30.0s per check" in out and "Total LLM time: 7m 40s" in out
    assert "cut short" not in out, "a run that asked every pair must not print an extrapolation"

    verifier.skipped = 7
    run_sample.print_timing_section(verifier, pairs_total=50, confirmed=2)
    out = capsys.readouterr().out
    assert "cut short" in out and "--dry-run" in out


# ----------------------------------------------------------------------
# Stage 2 rejections and report comparison
# ----------------------------------------------------------------------
def rejection_stub(polymarket_id):
    return types.SimpleNamespace(
        kalshi_id="K1", polymarket_id=polymarket_id, kalshi_question="kq", polymarket_question="pq",
        stage2_reasons=["different deadline"], stage2_risks=[], stage1_reason="same", same_matchup=False,
        k_yes_label="", pm_yes_label="", pm_outcomes=(), pm_source_id=polymarket_id, pm_outcome_index=0,
        rule_reason=None, pm_close_time=None, k_close_time=None,
    )


def test_stage2_rejections_are_recorded_saved_and_listed(tmp_path, monkeypatch, capsys):
    verifier = run_sample.InstrumentedVerifier()
    monkeypatch.setattr(run_sample.LLM_Verifier, "verify_with_rules", lambda self, pair: pair.polymarket_id == "P-ok")
    rejected, accepted = rejection_stub("P-bad"), rejection_stub("P-ok")

    assert verifier.verify_with_rules(rejected) is False
    assert verifier.verify_with_rules(accepted) is True
    assert verifier.stage2_rejected == [rejected]

    saved = json.loads(Path(run_sample.save_stage2_rejections(verifier, directory=str(tmp_path))).read_text())
    assert [p["polymarket_id"] for p in saved] == ["P-bad"]
    assert saved[0]["stage2_reasons"] == ["different deadline"]

    verifier.records.append((rejected, True))
    run_sample.print_candidate_sections(verifier, sample=5, seed=0)
    out = capsys.readouterr().out
    assert "STAGE 2 REJECTIONS (1)" in out and "stage 2: different deadline" in out


def test_no_rejections_means_no_file(tmp_path):
    assert run_sample.save_stage2_rejections(run_sample.InstrumentedVerifier(), directory=str(tmp_path)) is None


def test_review_lists_stage2_rejections_from_the_cache(tmp_path):
    cache = verdict_cache.VerdictCache(str(tmp_path / "verdicts.jsonl"))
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


def test_diff_reports_lost_new_and_shared_pairs(tmp_path):
    def entry(k, p):
        return {"kalshi_id": k, "polymarket_id": p, "kalshi_question": f"kq {k}", "polymarket_question": f"pq {p}"}

    report = tmp_path / "r.json"
    report.write_text(json.dumps({"summary": {}, "pairs": [entry("K1", "P1"), entry("K2", "P2")]}))
    old = run_sample.load_report_pairs(str(report))
    new = run_sample.pairs_by_key([entry("K2", "P2"), entry("K3", "P3")])

    text = run_sample.format_diff(old, new, "old.json", "new.json")

    assert "in both" in text
    assert "kq K1" in text and "kq K3" in text
    assert "kq K2" not in text, "shared pairs are only counted, not listed"


# ----------------------------------------------------------------------
# Market cache
# ----------------------------------------------------------------------
class Downloader:
    complete = True
    downloads = []

    async def list_all_markets(self):
        Downloader.downloads.append(1)
        return ["market"]


@pytest.fixture
def downloader(monkeypatch):
    Downloader.downloads = []
    monkeypatch.setattr(generate_pairs, "KalshiClient", Downloader)
    monkeypatch.setattr(generate_pairs, "PMClient", Downloader)
    return Downloader


def test_market_cache_downloads_once_then_reuses_the_file(tmp_path, monkeypatch, downloader):
    path = str(tmp_path / "cache.pkl")
    run_sample.install_market_cache(path, refresh=False)
    assert asyncio.run(generate_pairs.KalshiClient().list_all_markets()) == ["market"]
    assert asyncio.run(generate_pairs.PMClient().list_all_markets()) == ["market"]
    assert len(downloader.downloads) == 2

    # a fresh process: reinstall over the same file -> no new downloads
    monkeypatch.setattr(generate_pairs, "KalshiClient", Downloader)
    monkeypatch.setattr(generate_pairs, "PMClient", Downloader)
    run_sample.install_market_cache(path, refresh=False)
    asyncio.run(generate_pairs.KalshiClient().list_all_markets())
    asyncio.run(generate_pairs.PMClient().list_all_markets())
    assert len(downloader.downloads) == 2


def test_market_cache_is_discarded_when_the_market_layout_changed(tmp_path, downloader):
    path = tmp_path / "cache.pkl"
    path.write_bytes(pickle.dumps({"_layout": ["old", "fields"], "kalshi": ["stale"], "pm": ["stale"]}))
    run_sample.install_market_cache(str(path), refresh=False)

    assert asyncio.run(generate_pairs.KalshiClient().list_all_markets()) == ["market"]
    assert downloader.downloads == [1]


def test_partial_downloads_are_never_cached(tmp_path, downloader):
    downloader.complete = False
    try:
        path = tmp_path / "cache.pkl"
        run_sample.install_market_cache(str(path), refresh=False)
        client = generate_pairs.KalshiClient()
        assert asyncio.run(client.list_all_markets()) == ["market"]
        assert client.complete is False
        assert not path.exists()
    finally:
        downloader.complete = True
