"""Against the real local model (needs `ollama serve`): pytest -m llm

The rules texts are illustrative: they state what each platform's rules plausibly say, so
the model is judged on the distinction itself.
"""
from datetime import datetime, timezone

import pytest

from helpers import new_generator
from util.match_markets import CandidatePair, LLM_Verifier

pytestmark = pytest.mark.llm


def utc(*ymd):
    return datetime(*ymd, tzinfo=timezone.utc)


def rules_pair(k_title, k_rules, pm_title, pm_rules, k_close, pm_close, **extra):
    values = dict(
        polymarket_id="P", polymarket_question=pm_title, pm_deadline=(None, None), pm_cands=[], pm_rest=[],
        kalshi_id="K", kalshi_question=k_title, k_deadline=(None, None), k_cands=[], k_rest=[],
        k_close_time=utc(*k_close), pm_close_time=utc(*pm_close),
        k_rules=k_rules, pm_rules=pm_rules, k_outcomes=("Yes", "No"), pm_outcomes=("Yes", "No"),
    )
    values.update(extra)
    return CandidatePair(**values)


# ----------------------------------------------------------------------
# Stage 2 on pairs that are, or are not, the same bet
# ----------------------------------------------------------------------
STAGE2_CASES = [
    pytest.param(rules_pair(
        "Fed cuts rates in September 2026?",
        "Resolves Yes if the FOMC lowers the target range for the federal funds rate at its September 2026 meeting. Source: federalreserve.gov.",
        "Will the Fed cut rates at the September 2026 FOMC meeting?",
        "Resolves Yes if the FOMC lowers the target range for the federal funds rate at its September 15-16, 2026 meeting. Source: federalreserve.gov.",
        (2026, 9, 17), (2026, 9, 16), pm_deadline=(None, "09-01-2026"), k_deadline=(None, "09-01-2026"),
    ), True, id="same-decision"),
    pytest.param(rules_pair(
        "Will Spain win the 2026 World Cup?",
        "Resolves Yes if the Spanish national team is the winner of the 2026 FIFA World Cup.",
        "Will Spain win the 2026 FIFA World Cup?",
        "Resolves Yes if Spain wins the 2026 FIFA World Cup final.",
        (2026, 7, 19), (2026, 7, 19),
    ), True, id="same-winner-market"),
    pytest.param(rules_pair(
        "Will Friedrich Merz leave Chancellor of Germany before Jan 1, 2027?",
        "Resolves Yes if Friedrich Merz ceases to be Chancellor of Germany for any reason before Jan 1, 2027.",
        "Friedrich Merz out as Chancellor of Germany by December 31, 2026?",
        "Resolves Yes if Friedrich Merz ceases to be Chancellor of Germany for any reason between now and December 31, 2026.",
        (2027, 1, 1), (2026, 12, 31), k_deadline=("before", "01-01-2027"), pm_deadline=("by", "12-31-2026"),
    ), True, id="same-bet-by-vs-before-deadline"),
    pytest.param(rules_pair(
        "Will Erling Haaland score more than 9 goals at the 2026 World Cup?",
        "Resolves Yes if Erling Haaland scores strictly more than 9 goals (10 or more) in the 2026 FIFA World Cup.",
        "Will Erling Haaland score 9+ goals at the 2026 World Cup?",
        "Resolves Yes if Haaland scores 9 or more goals during the 2026 FIFA World Cup, penalty shootout goals excluded.",
        (2026, 7, 20), (2026, 7, 20),
    ), False, id="at-least-vs-more-than"),
    pytest.param(rules_pair(
        "Will Bitcoin close above $150,000 on December 31, 2026?",
        "Resolves Yes if the CF Benchmarks BTC reference rate at 5:00 PM ET on December 31, 2026 is above $150,000.",
        "Will Bitcoin reach $150,000 by December 31, 2026?",
        "Resolves Yes if any Binance BTC/USDT 1-minute candle high reaches $150,000 between now and December 31, 2026 11:59 PM ET.",
        (2026, 12, 31), (2027, 1, 1),
    ), False, id="touch-anytime-vs-closing-price"),
    pytest.param(rules_pair(
        "Lakers vs. Celtics",
        "This market resolves to the team that wins the game on October 20, 2026.",
        "Will the Celtics win the game against the Lakers on October 20, 2026?",
        "Resolves Yes if the Boston Celtics defeat the Los Angeles Lakers on October 20, 2026.",
        (2026, 10, 21), (2026, 10, 21), pm_yes_label="Lakers", pm_outcomes=("Lakers", "Celtics"),
    ), False, id="yes-means-opposite-team"),
    pytest.param(rules_pair(
        "Donald Trump out before 2027?",
        "Resolves Yes if Donald Trump ceases to be President of the United States for any reason before Jan 1, 2027.",
        "Will Donald Trump be the next leader out before 2027? - Trump - USA President",
        "Resolves Yes if Donald Trump is the next of the listed world leaders to leave office before January 1, 2027. Resolves No if another listed leader leaves first.",
        (2027, 1, 1), (2026, 12, 31),
    ), False, id="next-leader-out"),
    pytest.param(rules_pair(
        "Will Pete Hegseth announce their departure as Secretary of Defense before Jan 1, 2027?",
        "Resolves Yes if Pete Hegseth publicly announces that he will leave the position of Secretary of Defense before Jan 1, 2027, even if the departure takes effect later.",
        "Pete Hegseth out as Secretary of Defense by December 31?",
        "Resolves Yes if Pete Hegseth ceases to be Secretary of Defense (resigns, is fired or is removed) between now and December 31, 2026.",
        (2027, 1, 1), (2026, 12, 31),
    ), False, id="announce-vs-actually-out"),
    pytest.param(rules_pair(
        "Will the Central Bank of Chile cut 1-25bps at the October Monetary Policy Meeting?",
        "Resolves Yes if the policy rate is lowered by at least 1 and at most 25 basis points at the October meeting.",
        "Will the Central Bank of Chile decrease the monetary policy rate by 25 bps at the October meeting? - 25 bps decrease",
        "Resolves Yes if the policy rate is decreased by exactly 25 basis points at the October meeting.",
        (2026, 10, 28), (2026, 10, 27),
    ), False, id="bucket-vs-exact-bps"),
    pytest.param(rules_pair(
        "Will any AI model have a score of at least 1600 before Jan 1, 2027 - At least 1600 score",
        "Resolves Yes if any model reaches an overall Arena score of at least 1600 on the main text leaderboard before Jan 1, 2027.",
        "Will any AI model reach 1600 Math Arena Score by December 31, 2026?",
        "Resolves Yes if any model reaches a score of 1600 on the Math category leaderboard of Arena by December 31, 2026.",
        (2027, 1, 1), (2026, 12, 31),
    ), False, id="math-arena-vs-overall"),
]


@pytest.mark.parametrize("candidate, expected", STAGE2_CASES)
def test_stage2_verdict(candidate, expected):
    verdict = LLM_Verifier().verify_with_rules(candidate)
    assert verdict is expected, f"reasons: {candidate.stage2_reasons}"


# ----------------------------------------------------------------------
# Stage 1
# ----------------------------------------------------------------------
@pytest.mark.parametrize("q1, q2, expected", [
    ("Will Erling Haaland lead the World Cup in goals?", "Will Erling Haaland score 9+ goals at the World Cup?", False),
    ("Will Cristiano Ronaldo win the Silver Boot?", "Will Cristiano Ronaldo finish as the tournament's second-leading goalscorer?", True),
    ("Will the Fed cut interest rates?", "Will the FOMC lower rates?", True),
    ("Will Messi and Ronaldo shake hands during the World Cup?", "Will Messi or Ronaldo have more goal contributions?", False),
    ("Will GPT-6 release before August?", "Will GPT-6 NOT release before August?", False),
])
def test_stage1_on_titles(q1, q2, expected):
    pair = new_generator().create_candidate_pair(pm_id="", k_id="", pm_q=q1, k_q=q2)
    if pair is None:
        assert expected is False, "unexpectedly rejected before the LLM check"
    else:
        assert LLM_Verifier().llm_check_pair(pair) is expected


def sides_pair(pm_title, pm_label, k_title, k_label):
    return CandidatePair(
        polymarket_id="55:0", polymarket_question=pm_title, pm_deadline=(None, None), pm_cands=["Barnsley", "Wolves"], pm_rest=[],
        kalshi_id="KXEPL-BAR", kalshi_question=k_title, k_deadline=(None, None), k_cands=["Barnsley"], k_rest=[],
        pm_yes_label=pm_label, k_yes_label=k_label, pm_outcomes=(pm_label, "other"), k_outcomes=("Yes", "No"),
        pm_close_time=utc(2026, 10, 20), k_close_time=utc(2026, 10, 20),
        pm_rules="This market is YES when the outcome wins; NO otherwise.", k_rules="Resolves Yes if Barnsley wins the match.",
    )


@pytest.mark.parametrize("candidate, expected", [
    pytest.param(sides_pair("Barnsley vs. Wolves - Barnsley", "Barnsley", "Barnsley wins", "Barnsley"), True, id="same-side"),
    pytest.param(sides_pair("Barnsley vs. Wolves - Wolves", "Wolves", "Barnsley wins", "Barnsley"), False, id="opposite-side-of-same-game"),
])
def test_stage1_respects_which_side_yes_means(candidate, expected):
    assert LLM_Verifier().llm_check_pair(candidate) is expected
