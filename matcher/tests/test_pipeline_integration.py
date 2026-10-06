"""
End-to-end (no LLM, no network) tests for the candidate-generation path:

    preprocess -> LookupTable (blocking) -> create_candidate_pair -> match()

Each stage has unit tests elsewhere; these check that the stages agree with
each other. A failing test here is a real gap unless noted.
"""
import asyncio
import dataclasses
import sys
from collections import Counter
from datetime import datetime
from pathlib import Path

import pytest
import spacy

ROOT_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT_DIR))

import generate_pairs
import util.text_extraction as text_extraction
from models import Market
from util.market_processor import LookupTable, MarketPreprocessor
from util.match_markets import CandidatePairGenerator

nlp = spacy.load("en_core_web_lg")
pre = MarketPreprocessor(nlp)


def make_market(platform, market_id, question):
    """Build a models.Market, filling any non-identity field with a neutral value
    so these tests survive changes to which optional fields Market carries."""
    values = {
        "platform": platform,
        "market_id": market_id,
        "question": question,
        "match_key": question,
        "url": "",
    }
    for f in dataclasses.fields(Market):
        if f.name in values or f.default is not dataclasses.MISSING:
            continue
        values[f.name] = datetime(2026, 12, 31) if f.type in (datetime, "datetime") else 0
    return Market(**values)


def processed(platform, market_id, question):
    return pre.preprocess(make_market(platform, market_id, question))


def candidates_of(table, market):
    """Markets returned by the blocking step, regardless of tuple layout."""
    return [row[-1] for row in table.sorted_lookup_by_market(market)]


def new_generator():
    return CandidatePairGenerator(nlp)


# ----------------------------------------------------------------------
# Accept gate: two markets resolving to the same two teams are a candidate
# even when spaCy finds no shared entities (abbreviation-only titles).
# ----------------------------------------------------------------------
SAME_MATCHUP_ACCEPTED = [
    ("KC vs BUF", "Will the Chiefs beat the Bills?"),
    ("BUF vs KC", "Will the Chiefs beat the Bills?"),
    ("KC vs BUF", "BUF vs KC"),
    ("BOS vs NYY", "Will the Red Sox beat the Yankees?"),
    ("Kansas City Chiefs vs Buffalo Bills: Winner?", "Will the Chiefs beat the Bills?"),
]


@pytest.mark.parametrize("k_q, pm_q", SAME_MATCHUP_ACCEPTED)
def test_same_matchup_becomes_candidate_pair(k_q, pm_q):
    pair = new_generator().create_candidate_pair("PM1", pm_q, "K1", k_q)
    assert pair is not None, (
        "Both questions resolve to the same two teams but the pair was "
        "rejected, most likely by the entity/keyword-overlap gate."
    )


DIFFERENT_MATCHUP_REJECTED = [
    ("Will the Chiefs beat the Bills?", "Will the Chiefs beat the Ravens?", "team_mismatch"),
    ("KC vs BUF", "KC vs DEN", "team_mismatch"),  # DEN: NFL/NBA only, KC: NFL/MLB -> resolves to NFL
    ("KC vs BUF", "Will the Chiefs win the Super Bowl?", "one_side_missing_team"),
    ("Will the Lakers beat the Celtics?", "Will the Chiefs beat the Bills?", "team_mismatch"),
]


@pytest.mark.parametrize("q1, q2, reason", DIFFERENT_MATCHUP_REJECTED)
def test_different_matchup_is_rejected_with_reason(q1, q2, reason):
    gen = new_generator()
    assert gen.create_candidate_pair("PM1", q1, "K1", q2) is None
    assert gen.reject_reasons[reason] == 1


def test_single_team_futures_still_pair_up():
    # Neither side is a two-team matchup, so the team guard must not apply.
    gen = new_generator()
    pair = gen.create_candidate_pair(
        "PM1", "Will the Chiefs win the Super Bowl?",
        "K1", "Kansas City Chiefs to win the Super Bowl?",
    )
    assert pair is not None


# ----------------------------------------------------------------------
# Blocking step (LookupTable)
# ----------------------------------------------------------------------
def test_blocking_surfaces_abbreviation_title_for_full_name_title():
    table = LookupTable()
    k = processed("kalshi", "K1", "KC vs BUF")
    p = processed("polymarket", "P1", "Will the Kansas City Chiefs beat the Buffalo Bills?")
    table.add(k)
    table.add(p)

    assert p in candidates_of(table, k)
    assert k in candidates_of(table, p)


def test_blocking_is_team_order_independent():
    table = LookupTable()
    k = processed("kalshi", "K1", "Bills vs Chiefs")
    p = processed("polymarket", "P1", "Chiefs vs Bills")
    table.add(k)
    table.add(p)

    assert p in candidates_of(table, k)


def test_blocking_ranks_same_matchup_above_shared_entity_only():
    table = LookupTable()
    k = processed("kalshi", "K1", "Kansas City Chiefs vs Buffalo Bills: Winner?")
    same_game = processed("polymarket", "P1", "Will the Chiefs beat the Bills?")
    futures = processed("polymarket", "P2", "Will the Kansas City Chiefs win the Super Bowl?")
    for m in (k, same_game, futures):
        table.add(m)

    ranked = candidates_of(table, k)
    assert same_game in ranked
    assert ranked[0] == same_game


def test_blocking_does_not_surface_unrelated_matchup():
    table = LookupTable()
    k = processed("kalshi", "K1", "Kansas City Chiefs vs Buffalo Bills: Winner?")
    other = processed("polymarket", "P1", "Will the Ravens beat the Bengals?")
    table.add(k)
    table.add(other)

    assert other not in candidates_of(table, k)


def test_blocking_never_returns_same_platform_markets():
    table = LookupTable()
    k1 = processed("kalshi", "K1", "Kansas City Chiefs vs Buffalo Bills: Winner?")
    k2 = processed("kalshi", "K2", "Buffalo Bills vs Kansas City Chiefs: Spread")
    table.add(k1)
    table.add(k2)

    assert k2 not in candidates_of(table, k1)


def test_sorted_lookup_rows_expose_market_as_last_element():
    # generate_pairs.py indexes into these rows, so the layout is a contract.
    table = LookupTable()
    k = processed("kalshi", "K1", "KC vs BUF")
    p = processed("polymarket", "P1", "Chiefs vs Bills")
    table.add(k)
    table.add(p)

    rows = table.sorted_lookup_by_market(k)
    assert rows
    assert rows[0][-1] == p


# ----------------------------------------------------------------------
# generate_pairs.match() wiring, with fake clients and a fake verifier.
# Catches callers that index into sorted_lookup_by_market rows wrongly.
# ----------------------------------------------------------------------
class _FakeClient:
    def __init__(self, markets):
        self._markets = markets

    async def list_all_markets(self):
        return self._markets


class _ApproveAll:
    def __init__(self):
        self.call_outcomes = Counter()

    def llm_check_pair(self, pair):
        return True


def _run_match(monkeypatch, kalshi_markets, pm_markets):
    monkeypatch.setattr(generate_pairs, "KalshiClient", lambda: _FakeClient(kalshi_markets))
    monkeypatch.setattr(generate_pairs, "PMClient", lambda: _FakeClient(pm_markets))
    monkeypatch.setattr(generate_pairs, "LLM_Verifier", _ApproveAll)
    result = asyncio.run(generate_pairs.match())
    return result.kalshi_matches, result.pm_matches


def test_match_confirms_same_matchup_across_platforms(monkeypatch):
    kalshi = [make_market("kalshi", "K1", "KC vs BUF")]
    pm = [make_market("polymarket", "P1", "Will the Chiefs beat the Bills?")]

    kalshi_matches, pm_matches = _run_match(monkeypatch, kalshi, pm)

    confirmed = {(p.kalshi_id, p.polymarket_id) for p in kalshi_matches + pm_matches}
    assert confirmed == {("K1", "P1")}


def test_match_does_not_pair_unrelated_markets(monkeypatch):
    kalshi = [make_market("kalshi", "K1", "KC vs BUF")]
    pm = [make_market("polymarket", "P1", "Will the Ravens beat the Bengals?")]

    kalshi_matches, pm_matches = _run_match(monkeypatch, kalshi, pm)

    assert kalshi_matches + pm_matches == []


def test_match_uses_each_market_at_most_once(monkeypatch):
    kalshi = [make_market("kalshi", "K1", "KC vs BUF")]
    pm = [
        make_market("polymarket", "P1", "Will the Chiefs beat the Bills?"),
        make_market("polymarket", "P2", "Chiefs vs Bills: Winner?"),
    ]

    kalshi_matches, pm_matches = _run_match(monkeypatch, kalshi, pm)

    pairs = kalshi_matches + pm_matches
    assert len({p.kalshi_id for p in pairs}) == len(pairs)
    assert len({p.polymarket_id for p in pairs}) == len(pairs)


# ----------------------------------------------------------------------
# Same subject, different numbers: must be rejected before any LLM call.
# (README described a "number mismatch" filter that was never implemented.)
# ----------------------------------------------------------------------
NUMBER_MISMATCH_REJECTED = [
    (
        "Will Bitcoin be above $100k by December 31, 2026?",
        "Will Bitcoin be above $150k by December 31, 2026?",
    ),
    (
        "Will Erling Haaland score 9+ goals at the 2026 World Cup?",
        "Will Erling Haaland score 5+ goals at the 2026 World Cup?",
    ),
    (
        "Will the Chiefs beat the Bills by more than 3.5 points?",
        "Will the Chiefs beat the Bills by more than 6.5 points?",
    ),
    (
        "Will the Fed cut rates by 25 basis points in September 2026?",
        "Will the Fed cut rates by 50 basis points in September 2026?",
    ),
]


@pytest.mark.parametrize("q1, q2", NUMBER_MISMATCH_REJECTED)
def test_different_numeric_thresholds_are_rejected(q1, q2):
    assert new_generator().create_candidate_pair("PM1", q1, "K1", q2) is None


NUMBER_MATCH_ACCEPTED = [
    (
        "Will Bitcoin hit $150k before October?",
        "Will Bitcoin reach $150,000 by September 30, 2026?",
    ),
    (
        "Will Erling Haaland score 9+ goals at the 2026 World Cup?",
        "Will Erling Haaland score 9 or more goals at the 2026 World Cup?",
    ),
]


@pytest.mark.parametrize("q1, q2", NUMBER_MATCH_ACCEPTED)
def test_equivalent_numeric_phrasing_is_not_rejected(q1, q2):
    # Guards against a numeric filter that compares raw strings.
    assert new_generator().create_candidate_pair("PM1", q1, "K1", q2) is not None


# Same number, opposite direction. The most dangerous numeric case: these
# are exact opposites, not "different thresholds" - a filter that only
# compares the extracted VALUE (ignoring above/below, over/under) would
# wrongly treat these as consistent.
ABOVE_BELOW_SAME_NUMBER_REJECTED = [
    (
        "Will Bitcoin be above $150k by December 31, 2026?",
        "Will Bitcoin be below $150k by December 31, 2026?",
    ),
    (
        "Will the unemployment rate be above 4% in December 2026?",
        "Will the unemployment rate be below 4% in December 2026?",
    ),
]


@pytest.mark.parametrize("q1, q2", ABOVE_BELOW_SAME_NUMBER_REJECTED)
def test_same_number_opposite_direction_is_rejected(q1, q2):
    assert new_generator().create_candidate_pair("PM1", q1, "K1", q2) is None


# "N+" / "at least N" / "N or more" all describe the identical condition
# (>= N). These must be accepted as equivalent, not merely "not rejected
# because the filter is blind to this phrasing" - test_equivalent_numeric_
# phrasing_is_not_rejected above already covers the "9+" vs "9 or more"
# case; this adds "at least N" as a third equivalent phrasing of the same
# pair.
EQUIVALENT_THRESHOLD_PHRASING_ACCEPTED = [
    (
        "Will Erling Haaland score 9+ goals at the 2026 World Cup?",
        "Will Erling Haaland score at least 9 goals at the 2026 World Cup?",
    ),
]


@pytest.mark.parametrize("q1, q2", EQUIVALENT_THRESHOLD_PHRASING_ACCEPTED)
def test_equivalent_at_least_phrasing_is_not_rejected(q1, q2):
    assert new_generator().create_candidate_pair("PM1", q1, "K1", q2) is not None


# "9+" means >= 9 (9 counts). "More than 9" means > 9 (9 does NOT count).
# Same number, different condition - these must NOT be treated as equal
# just because the extracted number matches.
OFF_BY_ONE_THRESHOLD_REJECTED = [
    (
        "Will Erling Haaland score 9+ goals at the 2026 World Cup?",
        "Will Erling Haaland score more than 9 goals at the 2026 World Cup?",
    ),
]


@pytest.mark.parametrize("q1, q2", OFF_BY_ONE_THRESHOLD_REJECTED)
def test_at_least_vs_more_than_same_number_is_rejected(q1, q2):
    assert new_generator().create_candidate_pair("PM1", q1, "K1", q2) is None


# $150k / $150,000 / 150000 are the same value in different formatting and
# must be recognized as equal, not just "not obviously different".
EQUIVALENT_NUMBER_FORMATTING_ACCEPTED = [
    (
        "Will Bitcoin hit $150k before October?",
        "Will Bitcoin hit 150000 before October?",
    ),
]


@pytest.mark.parametrize("q1, q2", EQUIVALENT_NUMBER_FORMATTING_ACCEPTED)
def test_equivalent_number_formatting_is_not_rejected(q1, q2):
    assert new_generator().create_candidate_pair("PM1", q1, "K1", q2) is not None


def test_numeric_threshold_on_one_side_only_is_rejected():
    gen = new_generator()
    result = gen.create_candidate_pair(
        "PM1", "Will Bitcoin hit $150k before October?",
        "K1", "Will Bitcoin reach a new all-time high before October?",
    )
    assert result is None
    assert gen.reject_reasons["numeric_one_side_only"] == 1


def test_numeric_value_mismatch_is_counted_separately():
    gen = new_generator()
    result = gen.create_candidate_pair(
        "PM1", "Will Bitcoin hit $100k before October?",
        "K1", "Will Bitcoin hit $150k before October?",
    )
    assert result is None
    assert gen.reject_reasons["numeric_threshold_mismatch"] == 1


# ----------------------------------------------------------------------
# text_extraction leftovers
# ----------------------------------------------------------------------
def test_all_caps_two_team_title_is_still_a_matchup():
    result = text_extraction.check_professional_matchup("WILL THE CHIEFS BEAT THE BILLS?")
    assert set(result) == {"kansas city chiefs", "buffalo bills"}


def test_normalize_teams_names_lowercases_and_sorts():
    assert text_extraction.normalize_teams_names(("Kansas City Chiefs", "Buffalo Bills")) == (
        "buffalo bills",
        "kansas city chiefs",
    )


def test_normalize_text_collapses_whitespace_left_by_punctuation():
    # "St. Louis" must normalise so that the alias "st louis ..." can match.
    assert "st louis" in text_extraction.normalize_text("St. Louis Blues vs. Boston Bruins")


def test_multiword_alias_with_punctuation_matches():
    result = text_extraction.check_professional_matchup("St. Louis Blues vs. Boston Bruins")
    assert set(result) == {"st louis blues", "boston bruins"}
