"""--max-matches early stop, per-match checkpointing, progress logging and timing helpers."""
import asyncio
import json
import sys
import types
from collections import Counter
from pathlib import Path

import pytest

ROOT_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT_DIR))

import generate_pairs
import main as main_module
import run_sample
import util.log as log_module
from util.log import LogLevel


def raw(platform, market_id, question):
    return types.SimpleNamespace(
        platform=platform, market_id=market_id, question=question, match_key=question, url="",
        close_time=None, rules="", yes_label="", outcomes=("Yes", "No"),
    )


class Client:
    def __init__(self, markets):
        self.markets = markets
        self.complete = True

    async def list_all_markets(self):
        return self.markets


class ApproveAll:
    def __init__(self):
        self.call_outcomes = Counter()
        self.last_reason = "ok"
        self.asked = []

    def llm_check_pair(self, pair):
        self.asked.append((pair.kalshi_id, pair.polymarket_id))
        self.call_outcomes["match_True"] += 1
        return True


TEAMS = ["Chiefs vs Bills", "Ravens vs Bengals", "Lakers vs Celtics", "Yankees vs Dodgers", "Oilers vs Bruins"]


def run_match(monkeypatch, max_matches=None, on_confirm=None, verifier=None):
    kalshi = [raw("kalshi", f"K{i}", t) for i, t in enumerate(TEAMS)]
    pm = [raw("polymarket", f"P{i}", t) for i, t in enumerate(TEAMS)]
    verifier = verifier or ApproveAll()
    monkeypatch.setattr(generate_pairs, "KalshiClient", lambda: Client(kalshi))
    monkeypatch.setattr(generate_pairs, "PMClient", lambda: Client(pm))
    monkeypatch.setattr(generate_pairs, "LLM_Verifier", lambda: verifier)
    return asyncio.run(generate_pairs.match(max_matches=max_matches, on_confirm=on_confirm)), verifier


def test_without_a_limit_every_market_is_matched(monkeypatch):
    result, _ = run_match(monkeypatch)
    assert len(result.confirmed) == len(TEAMS)
    assert result.stopped_early is False


@pytest.mark.parametrize("limit", [1, 2, 3])
def test_run_stops_as_soon_as_the_limit_is_reached(monkeypatch, limit):
    result, verifier = run_match(monkeypatch, max_matches=limit)

    assert len(result.confirmed) == limit
    assert result.stopped_early is True
    assert len(verifier.asked) == limit, "no further LLM calls after the limit"


def test_limit_larger_than_possible_is_not_reported_as_early_stop(monkeypatch):
    result, _ = run_match(monkeypatch, max_matches=99)
    assert len(result.confirmed) == len(TEAMS)
    assert result.stopped_early is False


def test_limit_counts_matches_across_both_passes(monkeypatch):
    # Only Polymarket-side sources can match once Kalshi markets run out of partners.
    result, _ = run_match(monkeypatch, max_matches=len(TEAMS))
    assert len(result.confirmed) == len(TEAMS)
    assert result.stopped_early is True


def test_on_confirm_is_called_once_per_pair_with_elapsed_time(monkeypatch):
    seen = []
    result, _ = run_match(monkeypatch, max_matches=3, on_confirm=lambda pair, elapsed: seen.append((pair.kalshi_id, elapsed)))

    assert [k for k, _ in seen] == [p.kalshi_id for p in result.confirmed]
    assert all(elapsed >= 0 for _, elapsed in seen)


def test_confirmed_pairs_are_logged_as_they_happen(monkeypatch, capsys):
    log_module.set_level(LogLevel.LOW)
    run_match(monkeypatch, max_matches=2)
    out = capsys.readouterr().out

    assert "CONFIRMED #1" in out and "CONFIRMED #2" in out and "CONFIRMED #3" not in out
    log_module.set_level(LogLevel.LOW)


def test_confirmed_lines_are_silent_when_logging_is_off(monkeypatch, capsys):
    log_module.set_level(LogLevel.OFF)
    run_match(monkeypatch, max_matches=2)
    assert "CONFIRMED" not in capsys.readouterr().out
    log_module.set_level(LogLevel.LOW)


def test_time_based_progress_line_includes_rate_and_counts(monkeypatch, capsys):
    monkeypatch.setattr(generate_pairs, "PROGRESS_SECONDS", 0)
    log_module.set_level(LogLevel.LOW)
    run_match(monkeypatch, max_matches=2)
    out = capsys.readouterr().out

    assert "LLM calls=" in out and "/min)" in out and "confirmed=" in out and "/2" in out
    log_module.set_level(LogLevel.LOW)


def test_clock_format():
    assert generate_pairs._clock(0) == "0h00m00s"
    assert generate_pairs._clock(3725) == "1h02m05s"


# ----------------------------------------------------------------------
# Checkpoint file
# ----------------------------------------------------------------------
def test_checkpoint_appends_one_json_line_per_pair(tmp_path, monkeypatch):
    path, on_confirm = main_module.open_checkpoint(str(tmp_path))
    run_match(monkeypatch, max_matches=3, on_confirm=on_confirm)

    lines = Path(path).read_text().splitlines()
    assert len(lines) == 3
    record = json.loads(lines[0])
    assert record["kalshi_id"].startswith("K") and "confirmed_after_seconds" in record
    assert record["polymarket_source_id"]


def test_checkpoint_survives_an_interrupted_run(tmp_path, monkeypatch):
    path, on_confirm = main_module.open_checkpoint(str(tmp_path))

    class Interrupting(ApproveAll):
        def llm_check_pair(self, pair):
            if len(self.asked) == 2:
                raise KeyboardInterrupt
            return super().llm_check_pair(pair)

    with pytest.raises(KeyboardInterrupt):
        run_match(monkeypatch, on_confirm=on_confirm, verifier=Interrupting())

    assert len(Path(path).read_text().splitlines()) == 2, "pairs found before the interruption are on disk"


def test_report_notes_an_early_stop(monkeypatch):
    result, _ = run_match(monkeypatch, max_matches=1)
    assert "stopped early" in main_module.format_report(result)
    full, _ = run_match(monkeypatch)
    assert "stopped early" not in main_module.format_report(full)


# ----------------------------------------------------------------------
# Timing helpers in run_sample
# ----------------------------------------------------------------------
def pair_stub():
    return types.SimpleNamespace(kalshi_id="K", polymarket_id="P")


def test_verifier_measures_time_per_stage(monkeypatch):
    verifier = run_sample.InstrumentedVerifier()
    monkeypatch.setattr(run_sample.LLM_Verifier, "llm_check_pair", lambda self, pair: True)
    monkeypatch.setattr(run_sample.LLM_Verifier, "verify_with_rules", lambda self, pair: True)

    verifier.llm_check_pair(pair_stub())
    verifier.verify_with_rules(pair_stub())

    assert verifier.stage1_calls == 1 and verifier.stage2_calls == 1
    assert verifier.stage1_seconds >= 0 and verifier.stage2_seconds >= 0


def test_timing_is_saved_only_after_enough_calls(tmp_path, monkeypatch):
    monkeypatch.setattr(run_sample, "TIMING_PATH", str(tmp_path / "timing.json"))
    verifier = run_sample.InstrumentedVerifier()

    verifier.stage1_calls, verifier.stage1_seconds = 3, 30.0
    run_sample.save_timing(verifier)
    assert not (tmp_path / "timing.json").exists()

    verifier.stage1_calls, verifier.stage1_seconds = 10, 80.0
    verifier.stage2_calls, verifier.stage2_seconds = 2, 50.0
    run_sample.save_timing(verifier)
    saved = json.loads((tmp_path / "timing.json").read_text())
    assert saved == {
        "stage1_seconds_per_pair": 8.0,
        "stage1_approval_rate": 0.0,
        "stage2_seconds_per_pair": 25.0,
    }


def test_timing_records_the_stage1_approval_rate(tmp_path, monkeypatch):
    monkeypatch.setattr(run_sample, "TIMING_PATH", str(tmp_path / "timing.json"))
    verifier = run_sample.InstrumentedVerifier()
    verifier.stage1_calls, verifier.stage1_seconds = 20, 160.0
    verifier.call_outcomes["match_True"] = 5

    run_sample.save_timing(verifier)

    assert json.loads((tmp_path / "timing.json").read_text())["stage1_approval_rate"] == 0.25


def test_dry_run_projects_full_run_time_from_measured_speed(tmp_path, monkeypatch, capsys):
    path = tmp_path / "timing.json"
    path.write_text(json.dumps({
        "stage1_seconds_per_pair": 8.0, "stage2_seconds_per_pair": 25.0, "stage1_approval_rate": 0.25,
    }))
    monkeypatch.setattr(run_sample, "TIMING_PATH", str(path))

    run_sample.print_timing_section(run_sample.InstrumentedVerifier(dry_run=True), pairs_total=3600, confirmed=0)
    out = capsys.readouterr().out

    assert "8.0s per stage-1 pair" in out and "25% of stage-1 pairs go on to stage 2" in out
    assert "stage 1: 8h 00m" in out, "3600 pairs x 8s"
    assert "stage 2: 6h 15m" in out, "3600 pairs x 25% x 25s"
    assert "total: 14h 15m" in out


def test_dry_run_without_measurements_explains_how_to_get_them(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(run_sample, "TIMING_PATH", str(tmp_path / "missing.json"))
    run_sample.print_timing_section(run_sample.InstrumentedVerifier(dry_run=True), pairs_total=100, confirmed=0)
    assert "--max-llm 20" in capsys.readouterr().out


def test_real_run_timing_section_reports_speed_and_extrapolates(capsys):
    verifier = run_sample.InstrumentedVerifier()
    verifier.stage1_calls, verifier.stage1_seconds = 50, 400.0
    verifier.stage2_calls, verifier.stage2_seconds = 2, 60.0

    run_sample.print_timing_section(verifier, pairs_total=3000, confirmed=2)
    out = capsys.readouterr().out

    assert "8.0s per pair" in out and "30.0s per check" in out
    assert "Total LLM time: 7m 40s" in out
    assert "cut short" not in out, "a run that asked every pair must not print an extrapolation"


def test_cut_short_real_run_points_to_the_dry_run_estimate(capsys):
    verifier = run_sample.InstrumentedVerifier()
    verifier.stage1_calls, verifier.stage1_seconds = 50, 400.0
    verifier.skipped = 7

    run_sample.print_timing_section(verifier, pairs_total=50, confirmed=2)
    out = capsys.readouterr().out

    assert "cut short" in out and "--dry-run" in out


def test_stage2_rejections_are_recorded_and_saved(tmp_path, monkeypatch):
    verifier = run_sample.InstrumentedVerifier()
    monkeypatch.setattr(run_sample.LLM_Verifier, "verify_with_rules", lambda self, pair: pair.polymarket_id == "P-ok")

    rejected = types.SimpleNamespace(
        kalshi_id="K1", polymarket_id="P-bad", kalshi_question="kq", polymarket_question="pq",
        stage2_reasons=["different deadline"], stage2_risks=[], stage1_reason="same", same_matchup=False,
        k_yes_label="", pm_yes_label="", pm_outcomes=(), pm_source_id="P-bad", pm_outcome_index=0,
        pm_close_time=None, k_close_time=None,
    )
    accepted = types.SimpleNamespace(**{**rejected.__dict__, "polymarket_id": "P-ok"})

    assert verifier.verify_with_rules(rejected) is False
    assert verifier.verify_with_rules(accepted) is True
    assert verifier.stage2_rejected == [rejected]

    path = run_sample.save_stage2_rejections(verifier, directory=str(tmp_path))
    saved = json.loads(Path(path).read_text())
    assert [p["polymarket_id"] for p in saved] == ["P-bad"]
    assert saved[0]["stage2_reasons"] == ["different deadline"]


def test_no_rejections_means_no_file(tmp_path):
    assert run_sample.save_stage2_rejections(run_sample.InstrumentedVerifier(), directory=str(tmp_path)) is None


def test_candidate_sections_list_stage2_rejections_with_reasons(capsys):
    verifier = run_sample.InstrumentedVerifier()
    pair = types.SimpleNamespace(
        kalshi_id="K1", polymarket_id="P1", kalshi_question="kq text", polymarket_question="pq text",
        stage2_reasons=["different deadline"], same_matchup=False,
    )
    verifier.records.append((pair, True))
    verifier.stage2_rejected.append(pair)

    run_sample.print_candidate_sections(verifier, sample=5, seed=0)
    out = capsys.readouterr().out

    assert "STAGE 2 REJECTIONS (1)" in out and "stage 2: different deadline" in out


def test_format_duration():
    assert run_sample.format_duration(59) == "0m 59s"
    assert run_sample.format_duration(3700) == "1h 01m"
