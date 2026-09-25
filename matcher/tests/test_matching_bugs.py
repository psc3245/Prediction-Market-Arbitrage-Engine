"""
Bug-hunting tests for the matching pipeline.

Each test below encodes what the CORRECT behavior should be. A failing
test means the current code has that bug. Run with:

    pytest tests/test_matching_bugs.py -v

and paste the output back for triage. Nothing in util/ was changed to
make these pass - they're diagnostic only.
"""
import sys
from pathlib import Path
from datetime import date
from unittest import mock

import pytest
import spacy

ROOT_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT_DIR))

from util.match_markets import CandidatePairGenerator
from util.market_processor import MarketPreprocessor, LookupTable
import util.text_extraction as text_extraction

nlp = spacy.load("en_core_web_lg")

gen = CandidatePairGenerator(nlp)
pre = MarketPreprocessor(nlp)


class FakeOldMarket:
    """Stand-in for the `Market` dataclass in models.py, matching the
    duck-typed interface MarketPreprocessor.preprocess() expects."""
    def __init__(self, platform, market_id, question):
        self.platform = platform
        self.market_id = market_id
        self.question = question
        self.match_key = question
        self.url = ""


# ----------------------------------------------------------------------
# Bug 1: deadline qualifier (before/by/after) is picked by "does this
# word appear anywhere in the sentence", not by which one is actually
# attached to the date. before/by collapse to the same bucket in
# deadlines_match so mixing those two is harmless, but picking
# before/by over a real "after" (or vice versa) flips the comparison
# outcome entirely.
# ----------------------------------------------------------------------
QUALIFIER_PROXIMITY_TESTS = [
    (
        "Will the bill pass by unanimous vote after November 2026?",
        ("after", "11-01-2026"),
    ),
    (
        "Will the trade happen by Friday's deadline, after which talks resume, before December 2026?",
        ("before", "12-01-2026"),
    ),
]

@pytest.mark.parametrize("question, expected", QUALIFIER_PROXIMITY_TESTS)
def test_deadline_qualifier_matches_word_nearest_the_date(question, expected):
    qualifier, deadline, _ = text_extraction.get_deadline(question)
    assert (qualifier, deadline) == expected, (
        "get_deadline picks the qualifier by scanning the whole sentence "
        "for 'before'/'by'/'after' in that fixed priority order, not by "
        "proximity to the actual date it extracted."
    )


# ----------------------------------------------------------------------
# Bug 2: "this month" resolves to next month (correct, since it means
# "before next month starts"), but doesn't roll the year over in
# December - it produces a January date in the CURRENT (already-past)
# year instead of the following year.
# ----------------------------------------------------------------------
def test_this_month_deadline_rolls_over_year_in_december():
    with mock.patch("util.text_extraction.date") as mock_date:
        mock_date.today.return_value = date(2026, 12, 15)
        mock_date.side_effect = lambda *a, **kw: date(*a, **kw)

        result = text_extraction.get_deadline("Will the announcement come this month?")

    qualifier, deadline, _ = result
    assert deadline == "01-01-2027", (
        "In December, 'this month' should roll over into January of "
        "NEXT year, not January of the current year (which is already "
        "in the past relative to the December question)."
    )


# ----------------------------------------------------------------------
# Bug 3: constants.YEARS is a hardcoded ["2026", "2027", "2028"] list.
# Any question mentioning a year outside that window fails to extract
# a deadline at all, even when the year is written explicitly.
# ----------------------------------------------------------------------
FAR_FUTURE_YEAR_TESTS = [
    "Will X happen by 2029?",
    "Will X happen by 2030?",
]

@pytest.mark.parametrize("question", FAR_FUTURE_YEAR_TESTS)
def test_explicit_future_year_outside_hardcoded_list_is_still_recognized(question):
    result = text_extraction.get_deadline(question)
    assert result is not None, (
        "constants.YEARS only lists 2026-2028, so any explicitly stated "
        "year beyond that silently fails to parse as a deadline at all "
        "(get_deadline returns None even though a year is right there "
        "in the text)."
    )


# ----------------------------------------------------------------------
# Bug 4: has_negation() is a binary "contains any negation word" check.
# It doesn't track parity, so a double negation (which flips back to a
# positive/affirmative meaning) is indistinguishable from a single
# negation. Two questions with OPPOSITE real-world meanings can both
# be flagged has_negation=True and sail through the negation-mismatch
# guard as "consistent".
# ----------------------------------------------------------------------
def test_double_negation_is_distinguished_from_single_negation():
    single = "Will the deal fail to happen by December 2026?"
    double = "Will the deal not fail to happen by December 2026?"

    assert gen.has_even_negation(single) != gen.has_even_negation(double), (
        "'fail to happen' and 'not fail to happen' mean opposite things, "
        "but has_negation() just checks for presence of any negation "
        "word and returns True for both."
    )


def test_negation_mismatch_guard_rejects_opposite_meaning_pair():
    pm_q = "Will the merger fail to close by December 2026?"
    k_q = "Will the merger not fail to close by December 2026?"

    result = gen.create_candidate_pair("PM1", pm_q, "K1", k_q)
    assert result is None, (
        "These two questions are logical opposites (single vs. double "
        "negation), but create_candidate_pair's deterministic negation "
        "guard doesn't catch it - both sides register has_negation=True "
        "so the pair is waved through to the LLM stage instead of being "
        "rejected outright."
    )


# ----------------------------------------------------------------------
# Bug 5: deadlines_match's before/after "crossing" case only accepts
# EXACT 1-day adjacency (date2 + 1 == date1). Two windows that
# genuinely overlap by more than a single day at the boundary are
# rejected as incompatible.
# ----------------------------------------------------------------------
def test_deadlines_match_accepts_genuinely_overlapping_before_after_windows():
    # "before Sept 2" covers ... through Sept 1.
    # "after Aug 30" covers Aug 31 onward.
    # These overlap on Aug 31 - Sept 1, so they should be compatible.
    d1 = text_extraction.get_deadline("Will it happen before September 2, 2026?")
    d2 = text_extraction.get_deadline("Will it happen after August 30, 2026?")

    result = gen.deadlines_match(d1[0], d1[1], d2[0], d2[1])
    assert result is True, (
        "deadlines_match only accepts a before/after crossing when the "
        "two boundary dates are exactly one day apart (date2+1==date1). "
        "It rejects windows that genuinely overlap by a wider margin."
    )


# ----------------------------------------------------------------------
# Bug 6: the LookupTable used to generate candidate pairs in production
# (generate_pairs.py -> MarketPreprocessor + LookupTable) indexes ONLY
# raw spaCy entities and the predefined KEYWORD_GROUPS - team name
# dictionaries (NFL_TEAMS, NBA_TEAMS, ...) are never part of the index.
# A pair that check_professional_matchup would confirm is the same
# matchup can therefore never even reach create_candidate_pair, because
# the blocking step drops it first.
# ----------------------------------------------------------------------
def test_lookup_table_surfaces_matches_the_verifier_would_confirm():
    pm_q = "Will the Chiefs beat the Bills?"
    k_q = "Kansas City Chiefs vs Buffalo Bills: Winner?"

    # Sanity check: the final verifier's own team-matching logic agrees
    # these describe the same matchup.
    pm_teams = text_extraction.check_professional_matchup(pm_q)
    k_teams = text_extraction.check_professional_matchup(k_q)
    assert pm_teams and k_teams
    assert set(pm_teams) == set(k_teams)

    m_pm = pre.preprocess(FakeOldMarket("polymarket", "P1", pm_q))
    m_k = pre.preprocess(FakeOldMarket("kalshi", "K1", k_q))

    lookup_table = LookupTable()
    lookup_table.add(m_pm)
    lookup_table.add(m_k)

    candidates_for_k = lookup_table.lookup_by_market(m_k)
    assert m_pm in candidates_for_k, (
        "The LookupTable blocking step (used to build 'potential_matches' "
        "in generate_pairs.py) only indexes NER entities + KEYWORD_GROUPS. "
        "It has no notion of sports team aliases, so two questions about "
        "the exact same game never become a candidate pair in the first "
        "place - check_professional_matchup's alias-matching logic never "
        "gets a chance to run on them."
    )


# ----------------------------------------------------------------------
# Bug 7 (regression guard): entity extraction used to be done by two
# different pipelines that disagreed. It now lives in one place
# (text_extraction.get_candidates), so short-but-meaningful entities must
# be found there for both indexing and verification.
# ----------------------------------------------------------------------
def test_entity_extraction_finds_short_entities():
    question = "Will the EU regulate AI this year?"

    cands = text_extraction.get_candidates(question, nlp)

    assert cands, "get_candidates extracted nothing from a question with an obvious entity (EU)"


def test_get_candidates_handles_empty_question():
    assert text_extraction.get_candidates("", nlp) == []


# ----------------------------------------------------------------------
# Bug 8 (regression guard): "leftover condition text" is now produced by
# a single implementation and must never contain NOISE_WORDS.
# ----------------------------------------------------------------------
def test_get_whats_left_filters_noise_words():
    import util.constants as constants

    question = "Will the Fed cut interest rates before September?"

    deadline = text_extraction.get_deadline(question)
    cands = text_extraction.get_candidates(question, nlp)
    rest = text_extraction.get_whats_left(question, deadline, cands)

    assert not [w for w in rest if w in constants.NOISE_WORDS]


# ----------------------------------------------------------------------
# Bug 9: several team aliases in constants.py are ordinary English words
# or common tokens ("ten", "was", "car", "sea", "min", "den", ...).
# check_professional_matchup matches aliases with a plain word-boundary
# regex, so a question about ONE team that happens to contain such a word
# is read as a two-team matchup, and can then be paired with a real game.
# ----------------------------------------------------------------------
ALIAS_COLLISION_TESTS = [
    "Will the Chiefs win more than ten games?",      # "ten" -> Tennessee Titans
    "Will the Bills win the Super Bowl, and was the trade worth it?",  # "was" -> Washington Commanders
]

@pytest.mark.parametrize("question", ALIAS_COLLISION_TESTS)
def test_common_words_are_not_read_as_team_aliases(question):
    assert text_extraction.check_professional_matchup(question) is None, (
        "A common English word matched a team abbreviation, turning a "
        "single-team question into a fake two-team matchup."
    )


def test_all_caps_title_does_not_enable_abbreviation_matching():
    # A fully upper-cased title makes every word look like an abbreviation.
    q = "WILL THE CHIEFS WIN MORE THAN TEN GAMES?"
    assert text_extraction.check_professional_matchup(q) is None


def test_lowercase_abbreviations_are_not_teams():
    assert text_extraction.check_professional_matchup("kc vs buf") is None
    assert set(text_extraction.check_professional_matchup("KC vs BUF")) == {
        "kansas city chiefs",
        "buffalo bills",
    }


# ----------------------------------------------------------------------
# Bug 10: normalize_teams_names was a no-op, so the matchup
# key depends on the order teams appear in the question. "Chiefs vs
# Bills" and "Bills vs Chiefs" would land in different index buckets.
# ----------------------------------------------------------------------
def test_matchup_index_key_ignores_team_order():
    a = text_extraction.normalize_teams_names(("kansas city chiefs", "buffalo bills"))
    b = text_extraction.normalize_teams_names(("buffalo bills", "kansas city chiefs"))
    assert a == b


# ----------------------------------------------------------------------
# Preprocessor wiring: ProcessedMarket.professional_matchup is set only
# for true two-team matchups.
# ----------------------------------------------------------------------
def test_preprocess_sets_professional_matchup_only_for_two_team_games():
    game = pre.preprocess(FakeOldMarket("kalshi", "K1", "Kansas City Chiefs vs Buffalo Bills: Winner?"))
    future = pre.preprocess(FakeOldMarket("kalshi", "K2", "Will the Kansas City Chiefs win the Super Bowl?"))
    other = pre.preprocess(FakeOldMarket("kalshi", "K3", "Will the Fed cut rates before September?"))

    assert set(game.professional_matchup) == {"kansas city chiefs", "buffalo bills"}
    assert future.professional_matchup is None
    assert other.professional_matchup is None
