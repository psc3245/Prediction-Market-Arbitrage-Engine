"""generate_pairs.match() end to end with fake clients: stage wiring, early stop, checkpoints, reports, cached reruns."""
import asyncio
import json
from datetime import datetime
from pathlib import Path

import pytest

import generate_pairs
import main as main_module
import util.log as log_module
import util.match_markets as match_markets
import util.verdict_cache as verdict_cache
from helpers import GOOD, Ollama, ScriptedVerifier, StageOneOnly, make_pair, raw, run_match
from util.log import LogLevel
from util.match_markets import LLM_Verifier

KALSHI = [raw("kalshi", "K1", "KC vs BUF")]
PM = [raw("polymarket", "P1", "Chiefs vs Bills")]


def keys(result):
    return [(p.kalshi_id, p.polymarket_id) for p in result.confirmed]


# ----------------------------------------------------------------------
# Stage wiring
# ----------------------------------------------------------------------
def test_pair_is_confirmed_only_after_both_stages(monkeypatch):
    result = run_match(monkeypatch, ScriptedVerifier(stage1=True, stage2=True), KALSHI, PM)

    assert keys(result) == [("K1", "P1")]
    pair = result.confirmed[0]
    assert pair.stage1_reason == "stage one says so" and pair.stage2_reasons == ["rules agree"]
    assert pair.k_rules == "kalshi rules" and pair.pm_rules == "polymarket rules"
    assert pair.pm_outcomes == ("Yes", "No")


def test_standard_game_bets_are_confirmed_without_the_model(monkeypatch):
    game = "professional football game scheduled for January 3, 2027"
    kalshi = [raw("kalshi", "K1", f"Dallas wins the New York G vs Dallas {game}")]
    pm = [raw("polymarket", "P0", f"NY Giants wins the NY Giants vs DAL Cowboys {game}"),
          raw("polymarket", "P1", f"Dallas Cowboys wins the NY Giants vs DAL Cowboys {game}")]
    verifier = ScriptedVerifier(stage1=False)
    result = run_match(monkeypatch, verifier, kalshi, pm)

    assert keys(result) == [("K1", "P1")] and verifier.stage1_calls == []
    assert result.confirmed_by_rule == 1
    assert main_module.pair_to_dict(result.confirmed[0])["confirmed_by"] == "rule"


def test_stage2_rejection_blocks_the_match_and_is_remembered(monkeypatch):
    verifier = ScriptedVerifier(stage1=True, stage2=False)
    result = run_match(monkeypatch, verifier, KALSHI, PM)

    assert result.confirmed == []
    assert verifier.stage1_calls == [("K1", "P1")], "a stage-2 rejection must not be re-asked in the second pass"
    assert verifier.stage2_calls == [("K1", "P1")]


def test_stage2_without_verdict_is_not_a_match_and_may_be_retried(monkeypatch):
    verifier = ScriptedVerifier(stage1=True, stage2=None)
    result = run_match(monkeypatch, verifier, KALSHI, PM)

    assert result.confirmed == []
    assert len(verifier.stage1_calls) == 2, "an inconclusive pair may be retried by the second pass"


def test_stage1_rejection_is_final_and_skips_stage2(monkeypatch):
    verifier = ScriptedVerifier(stage1=False)
    run_match(monkeypatch, verifier, KALSHI, PM)

    assert verifier.stage1_calls == [("K1", "P1")], "not asked again in the second pass"
    assert verifier.stage2_calls == []


def test_non_boolean_verdicts_never_confirm(monkeypatch):
    assert run_match(monkeypatch, ScriptedVerifier(stage1="true"), KALSHI, PM).confirmed == []
    assert run_match(monkeypatch, ScriptedVerifier(stage2=1), KALSHI, PM).confirmed == []


def test_rejected_candidate_does_not_stop_the_search_for_another(monkeypatch):
    class PickySecond(ScriptedVerifier):
        def verify_with_rules(self, pair):
            super().verify_with_rules(pair)
            return pair.polymarket_id == "P2"

    pm = [raw("polymarket", "P1", "Chiefs vs Bills"), raw("polymarket", "P2", "Bills vs Chiefs: winner?")]
    assert keys(run_match(monkeypatch, PickySecond(), KALSHI, pm)) == [("K1", "P2")]


def test_unrelated_markets_are_not_paired_and_each_market_is_used_once(monkeypatch):
    unrelated = run_match(monkeypatch, ScriptedVerifier(), KALSHI, [raw("polymarket", "P1", "Will the Ravens beat the Bengals?")])
    assert unrelated.confirmed == []

    two_candidates = [raw("polymarket", "P1", "Will the Chiefs beat the Bills?"), raw("polymarket", "P2", "Chiefs vs Bills: Winner?")]
    assert len(run_match(monkeypatch, ScriptedVerifier(), KALSHI, two_candidates).confirmed) == 1


@pytest.mark.parametrize("pm_complete", [True, False])
def test_partial_market_lists_are_flagged_in_the_report(monkeypatch, pm_complete):
    result = run_match(monkeypatch, ScriptedVerifier(stage1=False), KALSHI, PM, pm_complete=pm_complete)
    report = main_module.format_report(result)

    assert result.pm_complete is pm_complete and result.kalshi_complete is True
    assert ("PARTIAL" in report) is (not pm_complete)


# ----------------------------------------------------------------------
# Early stop, progress and checkpoints
# ----------------------------------------------------------------------
TEAMS = ["Chiefs vs Bills", "Ravens vs Bengals", "Lakers vs Celtics", "Yankees vs Dodgers", "Oilers vs Bruins"]


def run_teams(monkeypatch, verifier=None, **kwargs):
    kalshi = [raw("kalshi", f"K{i}", t) for i, t in enumerate(TEAMS)]
    pm = [raw("polymarket", f"P{i}", t) for i, t in enumerate(TEAMS)]
    verifier = verifier or StageOneOnly()
    return run_match(monkeypatch, verifier, kalshi, pm, **kwargs), verifier


def test_without_a_limit_every_market_is_matched(monkeypatch):
    result, _ = run_teams(monkeypatch)
    assert len(result.confirmed) == len(TEAMS) and result.stopped_early is False


@pytest.mark.parametrize("limit", [1, 3])
def test_run_stops_as_soon_as_the_limit_is_reached(monkeypatch, limit):
    result, verifier = run_teams(monkeypatch, max_matches=limit)

    assert len(result.confirmed) == limit and result.stopped_early is True
    assert len(verifier.asked) == limit, "no further LLM calls after the limit"
    assert "stopped early" in main_module.format_report(result)


def test_limit_larger_than_possible_is_not_reported_as_early_stop(monkeypatch):
    result, _ = run_teams(monkeypatch, max_matches=99)
    assert len(result.confirmed) == len(TEAMS) and result.stopped_early is False
    assert "stopped early" not in main_module.format_report(result)


def test_on_confirm_is_called_once_per_pair_with_elapsed_time(monkeypatch):
    seen = []
    result, _ = run_teams(monkeypatch, max_matches=3, on_confirm=lambda pair, elapsed: seen.append((pair.kalshi_id, elapsed)))

    assert [k for k, _ in seen] == [p.kalshi_id for p in result.confirmed]
    assert all(elapsed >= 0 for _, elapsed in seen)


@pytest.mark.parametrize("level, shown", [(LogLevel.LOW, True), (LogLevel.OFF, False)])
def test_confirmed_pairs_are_logged_as_they_happen(monkeypatch, capsys, level, shown):
    log_module.set_level(level)
    run_teams(monkeypatch, max_matches=2)
    out = capsys.readouterr().out

    assert ("CONFIRMED #1" in out and "CONFIRMED #2" in out) is shown
    assert "CONFIRMED #3" not in out


def test_time_based_progress_line_includes_rate_and_counts(monkeypatch, capsys):
    monkeypatch.setattr(generate_pairs, "PROGRESS_SECONDS", 0)
    log_module.set_level(LogLevel.LOW)
    run_teams(monkeypatch, max_matches=2)
    out = capsys.readouterr().out

    assert "LLM calls=" in out and "/min)" in out and "confirmed=" in out and "/2" in out


def test_checkpoint_appends_one_json_line_per_pair(tmp_path, monkeypatch):
    path, on_confirm = main_module.open_checkpoint(str(tmp_path))
    run_teams(monkeypatch, max_matches=3, on_confirm=on_confirm)

    lines = Path(path).read_text().splitlines()
    assert len(lines) == 3
    record = json.loads(lines[0])
    assert record["kalshi_id"].startswith("K") and "confirmed_after_seconds" in record
    assert record["polymarket_source_id"]


def test_output_file_is_written_during_and_after_a_run(tmp_path, monkeypatch):
    out, seen = tmp_path / "markets.json", []
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(main_module, "OUTPUT_EVERY_SECONDS", 0)
    monkeypatch.setattr(main_module.signal, "signal", lambda *a: None)

    async def fake_match(max_matches=None, on_confirm=None):
        on_confirm(make_pair(), 1.0)
        seen.append(json.loads(out.read_text())["Complete"])
        return generate_pairs.MatchResult(kalshi_matches=[make_pair()])

    monkeypatch.setattr(main_module, "match", fake_match)
    asyncio.run(main_module.main(LogLevel.OFF, output_path=str(out)))
    assert seen == [False] and json.loads(out.read_text())["Complete"] is True


def test_checkpoint_survives_an_interrupted_run(tmp_path, monkeypatch):
    path, on_confirm = main_module.open_checkpoint(str(tmp_path))

    class Interrupting(StageOneOnly):
        def llm_check_pair(self, pair):
            if len(self.asked) == 2:
                raise KeyboardInterrupt
            return super().llm_check_pair(pair)

    with pytest.raises(KeyboardInterrupt):
        run_teams(monkeypatch, verifier=Interrupting(), on_confirm=on_confirm)

    assert len(Path(path).read_text().splitlines()) == 2, "pairs found before the interruption are on disk"


# ----------------------------------------------------------------------
# Report
# ----------------------------------------------------------------------
def sample_result():
    pair = make_pair(
        kalshi_question="KC vs BUF", polymarket_question="Chiefs vs Bills",
        k_close_time=datetime(2026, 12, 1), pm_close_time=datetime(2026, 12, 3),
        same_matchup=True, stage2_risks=["ESPN vs Sleeper"], stage2_reasons=["same"],
    )
    return generate_pairs.MatchResult(
        kalshi_matches=[pair], pm_matches=[],
        kalshi_fetched=100, pm_fetched=200, potential_matches=50, candidate_pairs=5,
        llm_outcomes={"match_True": 1, "match_False": 4},
        reject_reasons={"accepted": 5, "numeric_one_side_only": 15},
        runtime_seconds=12.5,
    )


def test_report_contains_funnel_pairs_and_fine_print():
    result = sample_result()
    report = main_module.format_report(result)

    assert len(result.confirmed) == 1 and result.llm_calls == 5
    assert "kalshi=100" in report and "polymarket=200" in report
    assert "numeric_one_side_only" in report
    assert "KC vs BUF" in report and "Chiefs vs Bills" in report
    assert "close-time delta 2.0d" in report and "team matchup" in report
    assert "fine print differs: ESPN vs Sleeper" in report


def test_report_handles_empty_result():
    assert "CONFIRMED PAIRS (0)" in main_module.format_report(generate_pairs.MatchResult())


def test_report_shows_reasons_and_stage2_counts(monkeypatch):
    verifier = ScriptedVerifier()
    verifier.call_outcomes.update({"stage2_confirmed": 3, "stage2_rejected": 2})
    report = main_module.format_report(run_match(monkeypatch, verifier, KALSHI, PM))

    assert "stage 1: stage one says so" in report and "stage 2: rules agree" in report
    assert "stage2_rejected" in report


def test_report_json_includes_audit_fields(tmp_path):
    result = sample_result()
    data = json.loads(Path(main_module.save_report(result, directory=str(tmp_path))).read_text())

    assert data["summary"]["confirmed"] == 1 and data["summary"]["pm_complete"] is True
    pair = data["pairs"][0]
    assert pair["close_time_delta_days"] == 2.0
    assert pair["stage2_reasons"] == ["same"] and pair["stage2_risks"] == ["ESPN vs Sleeper"]


# ----------------------------------------------------------------------
# Rerun from the verdict cache
# ----------------------------------------------------------------------
def test_second_run_makes_no_model_calls_and_finds_the_same_pairs(monkeypatch, tmp_path):
    ollama = Ollama(monkeypatch, [
        lambda payload: GOOD if payload["system"] == match_markets.RULES_SYSTEM_PROMPT else {"match": True, "reason": "same game"},
    ])

    def rerun():
        cache = verdict_cache.VerdictCache(str(tmp_path / "verdicts.jsonl"))
        return run_match(monkeypatch, LLM_Verifier(cache=cache), KALSHI, PM)

    first = rerun()
    assert len(ollama.payloads) == 3, "one stage-1 call and two stage-2 calls (both orders)"

    second = rerun()
    assert len(ollama.payloads) == 3, "everything is served from the cache"
    assert keys(second) == keys(first) == [("K1", "P1")]
    assert (first.cache_hits, second.cache_hits) == ({}, {"stage1": 1, "stage2": 1})
    assert second.llm_calls == 0
    assert second.confirmed[0].stage1_reason == "same game"
    assert second.confirmed[0].stage2_reasons == ["identical award", "identical award"]

    assert "verdict cache" not in main_module.format_report(first)
    assert "Served from verdict cache  stage 1: 1   stage 2: 1" in main_module.format_report(second)
