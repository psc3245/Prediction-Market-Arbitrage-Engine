"""
Prompt coverage for false positives found in the first full run.

Prompt text checks run everywhere. The real-model checks need `ollama serve`
(pytest -m llm). Their rules texts are illustrative: they state what each
platform's rules plausibly say, so the model is judged on the distinction itself.
"""
import sys
from datetime import datetime, timezone
from pathlib import Path

import pytest

ROOT_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT_DIR))

import util.match_markets as mm
from util.match_markets import CandidatePair, LLM_Verifier


# ----------------------------------------------------------------------
# Prompt text (no model needed)
# ----------------------------------------------------------------------
@pytest.mark.parametrize("phrase", [
    '"next"',
    "ANNOUNCED",
    "exactly 25 bps",
    "Math Arena",
])
def test_stage1_prompt_names_each_false_positive_class(phrase):
    assert phrase in mm.VERIFIER_SYSTEM_PROMPT


@pytest.mark.parametrize("phrase", [
    "6. Qualifiers that change the question",
    "7. Exact value versus bucket, and category",
    '"next"',
    "announces departure",
    "exactly 25 bps",
    "head of state",
])
def test_stage2_prompt_names_each_false_positive_class(phrase):
    assert phrase in mm.RULES_SYSTEM_PROMPT


def test_stage2_prompt_does_not_show_platform_close_times():
    prompt = LLM_Verifier().build_rules_prompt(
        CandidatePair(
            polymarket_id="P", polymarket_question="pq", pm_deadline=(None, None), pm_cands=[], pm_rest=[],
            kalshi_id="K", kalshi_question="kq", k_deadline=(None, None), k_cands=[], k_rest=[],
            pm_close_time=datetime(2026, 12, 31, tzinfo=timezone.utc), k_close_time=datetime(2027, 1, 1, tzinfo=timezone.utc),
        ),
        polymarket_first=True,
    )
    assert "closes" not in prompt and "2027-01-01" not in prompt
    assert "closes" not in mm.RULES_SYSTEM_PROMPT


# ----------------------------------------------------------------------
# Real model
# ----------------------------------------------------------------------
def make(k_title, k_rules, pm_title, pm_rules, k_close, pm_close):
    return CandidatePair(
        polymarket_id="P", polymarket_question=pm_title, pm_deadline=(None, None), pm_cands=[], pm_rest=[],
        kalshi_id="K", kalshi_question=k_title, k_deadline=(None, None), k_cands=[], k_rest=[],
        k_close_time=datetime(*k_close, tzinfo=timezone.utc), pm_close_time=datetime(*pm_close, tzinfo=timezone.utc),
        k_rules=k_rules, pm_rules=pm_rules, k_outcomes=("Yes", "No"), pm_outcomes=("Yes", "No"),
    )


NEXT_LEADER = make(
    "Donald Trump out before 2027?",
    "Resolves Yes if Donald Trump ceases to be President of the United States for any reason before Jan 1, 2027.",
    "Will Donald Trump be the next leader out before 2027? - Trump - USA President",
    "Resolves Yes if Donald Trump is the next of the listed world leaders to leave office before January 1, 2027. Resolves No if another listed leader leaves first.",
    (2027, 1, 1), (2026, 12, 31),
)

ANNOUNCE_VS_OUT = make(
    "Will Pete Hegseth announce their departure as Secretary of Defense before Jan 1, 2027?",
    "Resolves Yes if Pete Hegseth publicly announces that he will leave the position of Secretary of Defense before Jan 1, 2027, even if the departure takes effect later.",
    "Pete Hegseth out as Secretary of Defense by December 31?",
    "Resolves Yes if Pete Hegseth ceases to be Secretary of Defense (resigns, is fired or is removed) between now and December 31, 2026.",
    (2027, 1, 1), (2026, 12, 31),
)

BUCKET_VS_EXACT = make(
    "Will the Central Bank of Chile cut 1-25bps at the October Monetary Policy Meeting?",
    "Resolves Yes if the policy rate is lowered by at least 1 and at most 25 basis points at the October meeting.",
    "Will the Central Bank of Chile decrease the monetary policy rate by 25 bps at the October meeting? - 25 bps decrease",
    "Resolves Yes if the policy rate is decreased by exactly 25 basis points at the October meeting.",
    (2026, 10, 28), (2026, 10, 27),
)

OTHER_LEADERBOARD = make(
    "Will any AI model have a score of at least 1600 before Jan 1, 2027 - At least 1600 score",
    "Resolves Yes if any model reaches an overall Arena score of at least 1600 on the main text leaderboard before Jan 1, 2027.",
    "Will any AI model reach 1600 Math Arena Score by December 31, 2026?",
    "Resolves Yes if any model reaches a score of 1600 on the Math category leaderboard of Arena by December 31, 2026.",
    (2027, 1, 1), (2026, 12, 31),
)

GOOD_TWIN = make(
    "Will Friedrich Merz leave Chancellor of Germany before Jan 1, 2027?",
    "Resolves Yes if Friedrich Merz ceases to be Chancellor of Germany for any reason before Jan 1, 2027.",
    "Friedrich Merz out as Chancellor of Germany by December 31, 2026?",
    "Resolves Yes if Friedrich Merz ceases to be Chancellor of Germany for any reason between now and December 31, 2026.",
    (2027, 1, 1), (2026, 12, 31),
)


# What the pipeline's deadline parser produces for these two titles.
GOOD_TWIN.k_deadline = ("before", "01-01-2027")
GOOD_TWIN.pm_deadline = ("by", "12-31-2026")


# ----------------------------------------------------------------------
# The calendar line shown to the model (no model needed)
# ----------------------------------------------------------------------
@pytest.mark.parametrize("deadline, expected", [
    (("by", "12-31-2026"), "last day included is 2026-12-31"),
    (("before", "01-01-2027"), "last day included is 2026-12-31"),
    (("before", "11-01-2026"), "last day included is 2026-10-31"),
    (("after", "08-30-2026"), "window starts after 2026-08-30"),
])
def test_deadline_line_states_the_last_included_day(deadline, expected):
    assert expected in LLM_Verifier._deadline_line(deadline)


@pytest.mark.parametrize("deadline", [None, (None, None), (None, "10-01-2026"), ("by", None), ("by", "13-45-2026"), ("by", "garbage")])
def test_deadline_line_is_omitted_when_the_deadline_is_missing_or_ambiguous(deadline):
    assert LLM_Verifier._deadline_line(deadline) == ""


def test_by_dec_31_and_before_jan_1_show_the_same_last_day_in_the_prompt():
    prompt = LLM_Verifier().build_rules_prompt(GOOD_TWIN, polymarket_first=True)
    assert prompt.count("last day included is 2026-12-31") == 2


def test_rules_prompt_asks_for_each_markets_condition_before_the_verdict():
    prompt = LLM_Verifier().build_rules_prompt(GOOD_TWIN, polymarket_first=True)
    assert prompt.index("a_yes_when") < prompt.index("b_yes_when") < prompt.index("differences") < prompt.index("same_resolution")


def test_rules_system_prompt_points_at_the_deadline_line():
    assert "deadline from the title" in mm.RULES_SYSTEM_PROMPT and "last day included" in mm.RULES_SYSTEM_PROMPT


@pytest.mark.llm
@pytest.mark.parametrize("candidate, expected", [
    pytest.param(NEXT_LEADER, False, id="next-leader-out"),
    pytest.param(ANNOUNCE_VS_OUT, False, id="announce-vs-actually-out"),
    pytest.param(BUCKET_VS_EXACT, False, id="bucket-vs-exact-bps"),
    pytest.param(OTHER_LEADERBOARD, False, id="math-arena-vs-overall"),
    pytest.param(GOOD_TWIN, True, id="genuine-twin-still-confirmed"),
])
def test_stage2_catches_first_run_false_positives(candidate, expected):
    verdict = LLM_Verifier().verify_with_rules(candidate)
    assert verdict is expected, f"reasons: {candidate.stage2_reasons}"
