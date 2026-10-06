import asyncio
import json
import sys
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT_DIR))

import generate_pairs
import run_sample
from util.match_markets import CandidatePair


def pair(k="K1", p="P1"):
    return CandidatePair(
        polymarket_id=p, polymarket_question="pm q", pm_deadline=(None, None), pm_cands=[], pm_rest=[],
        kalshi_id=k, kalshi_question="k q", k_deadline=(None, None), k_cands=[], k_rest=[],
    )


def test_dry_run_verifier_never_calls_ollama_and_records_pairs(monkeypatch):
    def boom(*a, **k):
        raise AssertionError("dry run must not call Ollama")

    import httpx
    monkeypatch.setattr(httpx, "post", boom)
    verifier = run_sample.InstrumentedVerifier(dry_run=True)

    assert verifier.llm_check_pair(pair()) is False
    assert verifier.call_outcomes["dry_run"] == 1
    assert len(verifier.records) == 1


def test_max_llm_cap_returns_no_verdict_and_counts_skips():
    verifier = run_sample.InstrumentedVerifier(dry_run=True, max_calls=2)
    verdicts = [verifier.llm_check_pair(pair(p=f"P{i}")) for i in range(4)]

    assert verdicts == [False, False, None, None]
    assert verifier.skipped == 2
    assert sum(verifier.call_outcomes.values()) == 2


def test_diff_reports_lost_new_and_shared_pairs():
    def entry(k, p):
        return {"kalshi_id": k, "polymarket_id": p, "kalshi_question": f"kq {k}", "polymarket_question": f"pq {p}"}

    old = run_sample.pairs_by_key([entry("K1", "P1"), entry("K2", "P2")])
    new = run_sample.pairs_by_key([entry("K2", "P2"), entry("K3", "P3")])

    text = run_sample.format_diff(old, new, "old.json", "new.json")

    assert "in both" in text
    assert "kq K1" in text and "kq K3" in text
    assert "kq K2" not in text, "shared pairs are only counted, not listed"


def test_load_report_pairs_reads_main_report_format(tmp_path):
    path = tmp_path / "r.json"
    path.write_text(json.dumps({"summary": {}, "pairs": [
        {"kalshi_id": "K1", "polymarket_id": "P1", "kalshi_question": "a", "polymarket_question": "b"}
    ]}))
    assert ("K1", "P1") in run_sample.load_report_pairs(str(path))


def test_market_cache_downloads_once_then_reuses_file(tmp_path, monkeypatch):
    downloads = []

    class FakeClient:
        async def list_all_markets(self):
            downloads.append(1)
            return ["market"]

    path = str(tmp_path / "cache.pkl")
    monkeypatch.setattr(generate_pairs, "KalshiClient", FakeClient)
    monkeypatch.setattr(generate_pairs, "PMClient", FakeClient)

    run_sample.install_market_cache(path, refresh=False)
    assert asyncio.run(generate_pairs.KalshiClient().list_all_markets()) == ["market"]
    assert asyncio.run(generate_pairs.PMClient().list_all_markets()) == ["market"]
    assert len(downloads) == 2

    # fresh process simulated: reinstall over the same file -> no new downloads
    monkeypatch.setattr(generate_pairs, "KalshiClient", FakeClient)
    monkeypatch.setattr(generate_pairs, "PMClient", FakeClient)
    run_sample.install_market_cache(path, refresh=False)
    asyncio.run(generate_pairs.KalshiClient().list_all_markets())
    asyncio.run(generate_pairs.PMClient().list_all_markets())
    assert len(downloads) == 2
