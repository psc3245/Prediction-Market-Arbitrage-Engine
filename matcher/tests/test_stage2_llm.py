"""Stage 2 against the real local model (needs `ollama serve`): pytest -m llm"""
import sys
from datetime import datetime, timezone
from pathlib import Path

import pytest

ROOT_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT_DIR))

from util.match_markets import CandidatePair, LLM_Verifier


def pair(pm_q, pm_rules, k_q, k_rules, pm_close, k_close, pm_yes="", k_yes="", pm_out=("Yes", "No")):
    return CandidatePair(
        polymarket_id="P", polymarket_question=pm_q, pm_deadline=(None, None), pm_cands=[], pm_rest=[],
        kalshi_id="K", kalshi_question=k_q, k_deadline=(None, None), k_cands=[], k_rest=[],
        pm_close_time=datetime(*pm_close, tzinfo=timezone.utc), k_close_time=datetime(*k_close, tzinfo=timezone.utc),
        pm_rules=pm_rules, k_rules=k_rules, pm_yes_label=pm_yes, k_yes_label=k_yes,
        pm_outcomes=pm_out, k_outcomes=("Yes", "No"),
    )


CASES = [
    pytest.param(
        pair(
            "Will the Fed cut rates at the September 2026 FOMC meeting?",
            "Resolves Yes if the FOMC lowers the target range for the federal funds rate at its September 15-16, 2026 meeting. Source: federalreserve.gov.",
            "Fed cuts rates in September 2026?",
            "Resolves Yes if the FOMC lowers the target range for the federal funds rate at its September 2026 meeting. Source: federalreserve.gov.",
            (2026, 9, 16), (2026, 9, 17),
        ),
        True, id="same-decision",
    ),
    pytest.param(
        pair(
            "Will Erling Haaland score 9+ goals at the 2026 World Cup?",
            "Resolves Yes if Haaland scores 9 or more goals during the 2026 FIFA World Cup, penalty shootout goals excluded.",
            "Will Erling Haaland score more than 9 goals at the 2026 World Cup?",
            "Resolves Yes if Erling Haaland scores strictly more than 9 goals (10 or more) in the 2026 FIFA World Cup.",
            (2026, 7, 20), (2026, 7, 20),
        ),
        False, id="at-least-vs-more-than",
    ),
    pytest.param(
        pair(
            "Lakers vs. Celtics",
            "This market resolves to the team that wins the game on October 20, 2026.",
            "Will the Celtics win the game against the Lakers on October 20, 2026?",
            "Resolves Yes if the Boston Celtics defeat the Los Angeles Lakers on October 20, 2026.",
            (2026, 10, 21), (2026, 10, 21),
            pm_yes="Lakers", pm_out=("Lakers", "Celtics"),
        ),
        False, id="yes-means-opposite-team",
    ),
    pytest.param(
        pair(
            "Will Bitcoin reach $150,000 by December 31, 2026?",
            "Resolves Yes if any Binance BTC/USDT 1-minute candle high reaches $150,000 between now and December 31, 2026 11:59 PM ET.",
            "Will Bitcoin close above $150,000 on December 31, 2026?",
            "Resolves Yes if the CF Benchmarks BTC reference rate at 5:00 PM ET on December 31, 2026 is above $150,000.",
            (2027, 1, 1), (2026, 12, 31),
        ),
        False, id="touch-anytime-vs-closing-price",
    ),
    pytest.param(
        pair(
            "Will Spain win the 2026 FIFA World Cup?",
            "Resolves Yes if Spain wins the 2026 FIFA World Cup final.",
            "Will Spain win the 2026 World Cup?",
            "Resolves Yes if the Spanish national team is the winner of the 2026 FIFA World Cup.",
            (2026, 7, 19), (2026, 7, 19),
        ),
        True, id="same-winner-market",
    ),
]


@pytest.mark.llm
@pytest.mark.parametrize("candidate, expected", CASES)
def test_stage2_verdict_with_real_model(candidate, expected):
    if candidate.polymarket_question.startswith("Will the Fed cut rates"):
        # Both titles say "September 2026": the parser gives both the same month-only deadline.
        candidate.pm_deadline = candidate.k_deadline = (None, "09-01-2026")
    verifier = LLM_Verifier()
    verdict = verifier.verify_with_rules(candidate)

    assert verdict is expected, f"reasons: {candidate.stage2_reasons}"


def sides_pair(pm_title, pm_label, k_title, k_label):
    return CandidatePair(
        polymarket_id="55:0", polymarket_question=pm_title, pm_deadline=(None, None), pm_cands=["Barnsley", "Wolves"], pm_rest=[],
        kalshi_id="KXEPL-BAR", kalshi_question=k_title, k_deadline=(None, None), k_cands=["Barnsley"], k_rest=[],
        pm_yes_label=pm_label, k_yes_label=k_label, pm_outcomes=(pm_label, "other"), k_outcomes=("Yes", "No"),
        pm_close_time=datetime(2026, 10, 20, tzinfo=timezone.utc), k_close_time=datetime(2026, 10, 20, tzinfo=timezone.utc),
        pm_rules="This market is YES when the outcome wins; NO otherwise.", k_rules="Resolves Yes if Barnsley wins the match.",
    )


@pytest.mark.llm
@pytest.mark.parametrize("candidate, expected", [
    pytest.param(
        sides_pair("Barnsley vs. Wolves - Barnsley", "Barnsley", "Barnsley wins", "Barnsley"),
        True, id="same-side",
    ),
    pytest.param(
        sides_pair("Barnsley vs. Wolves - Wolves", "Wolves", "Barnsley wins", "Barnsley"),
        False, id="opposite-side-of-same-game",
    ),
])
def test_stage1_respects_which_side_yes_means(candidate, expected):
    assert LLM_Verifier().llm_check_pair(candidate) is expected
