"""Deadlines must end on the same day: "by X" includes X, "before X" does not."""
import sys
from pathlib import Path

import pytest
import spacy

ROOT_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT_DIR))

import util.constants as constants
import util.text_extraction as text_extraction
from util.match_markets import CandidatePairGenerator

nlp = spacy.load("en_core_web_lg")
gen = CandidatePairGenerator(nlp)


def deadlines_agree(q1: str, q2: str) -> bool:
    d1 = text_extraction.get_deadline(q1)
    d2 = text_extraction.get_deadline(q2)
    assert d1 is not None and d2 is not None, (d1, d2)
    return gen.deadlines_match(d1[0], d1[1], d2[0], d2[1])


def test_no_one_day_tolerance_remains():
    assert constants.TOLERANCE_DAYS == 0


SAME_WINDOW = [
    ("Will X happen before January 1, 2027?", "Will X happen by December 31, 2026?"),
    ("Will X happen by October 31, 2026?", "Will X happen before November 1, 2026?"),
    ("Will X happen before October 16, 2026?", "Will X happen by October 15, 2026?"),
    ("Will X happen before September 1, 2026?", "Will X happen by August 31, 2026?"),
    ("Will X happen by December 31, 2026?", "Will X happen by December 31, 2026?"),
    ("Will X happen before November 1, 2026?", "Will X happen before November 1, 2026?"),
    ("Will X happen in 2026?", "Will X happen by December 31, 2026?"),
    ("Will X happen before October?", "Will X happen by September 30, 2026?"),
]


@pytest.mark.parametrize("q1, q2", SAME_WINDOW)
def test_windows_ending_on_the_same_day_match(q1, q2):
    assert deadlines_agree(q1, q2)
    assert deadlines_agree(q2, q1), "the comparison is symmetric"


ONE_DAY_APART = [
    # Dec 31 itself counts for "before Jan 1" but not for "before Dec 31".
    ("Will X happen before January 1, 2027?", "Will X happen before December 31, 2026?"),
    ("Will X happen before November 1, 2026?", "Will X happen before October 31, 2026?"),
    # Nov 1 counts for "by Nov 1" but not for "before Nov 1".
    ("Will X happen by November 1, 2026?", "Will X happen before November 1, 2026?"),
    ("Will X happen by August 5, 2026?", "Will X happen by August 6, 2026?"),
    ("Will X happen by December 31, 2026?", "Will X happen before December 31, 2026?"),
]


@pytest.mark.parametrize("q1, q2", ONE_DAY_APART)
def test_windows_one_day_apart_do_not_match(q1, q2):
    assert not deadlines_agree(q1, q2)
    assert not deadlines_agree(q2, q1)


def test_before_after_overlap_rules_are_unchanged():
    assert deadlines_agree("Will it happen before September 2, 2026?", "Will it happen after August 30, 2026?")
    assert not deadlines_agree("Will it happen before June 2026?", "Will it happen after June 2026?")


def test_by_shifts_only_the_by_side_in_a_cross_comparison():
    # "by Aug 31" ends Sep 1, which is after "after Aug 30": the windows overlap.
    assert deadlines_agree("Will it happen by August 31, 2026?", "Will it happen after August 30, 2026?")


# ----------------------------------------------------------------------
# Real pairs from the first full run (Merz, Putin-style "out before" markets)
# ----------------------------------------------------------------------
def test_merz_before_jan_1_is_not_paired_with_before_dec_31():
    local = CandidatePairGenerator(nlp)
    pair = local.create_candidate_pair(
        "665513", "Friedrich Merz out as Chancellor of Germany before December 31, 2026?",
        "KXLEADERSOUT-27JAN01-FMERCGER", "Will Friedrich Merz leave Chancellor of Germany before Jan 1, 2027?",
    )
    assert pair is None
    assert local.reject_reasons["deadline_mismatch"] == 1


def test_merz_before_jan_1_is_paired_with_by_dec_31():
    pair = CandidatePairGenerator(nlp).create_candidate_pair(
        "665514", "Friedrich Merz out as Chancellor of Germany by December 31, 2026?",
        "KXLEADERSOUT-27JAN01-FMERCGER", "Will Friedrich Merz leave Chancellor of Germany before Jan 1, 2027?",
    )
    assert pair is not None


def test_before_nov_1_is_not_paired_with_before_oct_31():
    local = CandidatePairGenerator(nlp)
    assert local.create_candidate_pair(
        "4597026", "Friedrich Merz out as Chancellor of Germany before October 31, 2026?",
        "KXLEAVEMERZ-29JAN01-26NOV01", "Will Friedrich Merz leave Chancellor of Germany before Nov 1, 2026?",
    ) is None


def test_gpt_by_july_31_is_paired_with_before_aug_1_but_not_before_july_31():
    local = CandidatePairGenerator(nlp)
    assert local.create_candidate_pair(
        "2100070", "GPT-5.6 released by July 31, 2026?",
        "KXGPT", "Will OpenAI release GPT-5.6 before Aug 1, 2026?",
    ) is not None
    assert local.create_candidate_pair(
        "2100070", "GPT-5.6 released by July 31, 2026?",
        "KXGPT", "Will OpenAI release GPT-5.6 before Jul 31, 2026?",
    ) is None


# ----------------------------------------------------------------------
# "by" is also the word for amounts; it only qualifies a date right in front of it
# ----------------------------------------------------------------------
@pytest.mark.parametrize("question", [
    "Will the Fed cut rates by 25 basis points in September 2026?",
    "Will China’s CPI increase by ≤0.4% in September 2026?",
    "Will Argentina win by more than 1.5 goals in September 2026?",
    "Will the unemployment rate rise by 0.3 points in September 2026?",
])
def test_by_before_an_amount_is_not_a_deadline_qualifier(question):
    qualifier, deadline, _ = text_extraction.get_deadline(question)
    assert qualifier is None
    assert deadline == "09-01-2026"


@pytest.mark.parametrize("question, expected", [
    ("Will it happen by August 31, 2026?", "by"),
    ("Will it happen by the end of December 2026?", "by"),
    ("Will it happen by Oct. 15, 2026?", "by"),
    ("Will it happen before October 15, 2026?", "before"),
])
def test_by_directly_in_front_of_a_date_still_qualifies_it(question, expected):
    assert text_extraction.get_deadline(question)[0] == expected


@pytest.mark.parametrize("question", [
    "Will Libya hold an election in September 2026?",
    "Will the baby be born in September 2026?",
    "Will Ruby win in September 2026?",
])
def test_by_inside_another_word_is_not_a_qualifier(question):
    assert text_extraction.get_deadline(question)[0] is None


def test_cpi_more_than_and_at_most_pair_is_rejected_for_the_number_not_the_deadline():
    local = CandidatePairGenerator(nlp)
    assert local.create_candidate_pair(
        "P", "Will CPI rise more than 0.4% in September 2026?",
        "K", "Will China’s CPI increase by ≤0.4% in September 2026?",
    ) is None
    assert local.reject_reasons["deadline_mismatch"] == 0
    assert local.reject_reasons["numeric_threshold_mismatch"] == 1


def test_amount_phrasing_does_not_break_a_genuine_pair():
    local = CandidatePairGenerator(nlp)
    assert local.create_candidate_pair(
        "P", "Will the Fed cut rates by 25 basis points in September 2026?",
        "K", "Will the Federal Reserve cut interest rates by 25 bps in September 2026?",
    ) is not None


# ----------------------------------------------------------------------
# Found by replaying the first full run's 198 confirmed pairs
# ----------------------------------------------------------------------
def test_a_qualifier_after_the_date_does_not_override_the_one_in_front():
    # Kalshi writes "title - sub title": "...by Nov 30, 2026 - Before December 2026".
    question = "WIll GTA6 be released by Nov 30, 2026 - Before December 2026"
    assert text_extraction.get_deadline(question)[:2] == ("by", "11-30-2026")


def test_gta_pair_from_the_first_run_still_matches():
    assert CandidatePairGenerator(nlp).create_candidate_pair(
        "3762773", "GTA VI released by November 30?",
        "KXGTA6-26NOV30", "WIll GTA6 be released by Nov 30, 2026? - Before December 2026",
    ) is not None


@pytest.mark.parametrize("question", [
    "Will Nicolas Maduro be the head of state of Venezuela on Dec 31, 2026?",
    "Will the Fed meet on October 28, 2026?",
])
def test_a_bare_day_includes_that_day(question):
    assert text_extraction.get_deadline(question)[0] == "by"


def test_bare_month_without_a_day_is_not_made_inclusive():
    assert text_extraction.get_deadline("Will X happen in October 2026?")[0] is None
    assert text_extraction.get_deadline("Will the announcement come this month?")[0] is None


def test_venezuela_on_dec_31_matches_end_of_2026():
    assert CandidatePairGenerator(nlp).create_candidate_pair(
        "1105744", "Will Nicolas Maduro be the leader of Venezuela end of 2026?",
        "KXVENEZUELALEADER-26DEC31-NMAD", "Will Nicolas Maduro be the head of state of Venezuela on Dec 31, 2026?",
    ) is not None


def test_qualifiers_in_front_of_the_date_still_choose_the_closest():
    assert text_extraction.get_deadline("Will it happen by end of year, before December 2026?")[0] == "before"
    assert text_extraction.get_deadline("Will the bill pass by unanimous vote after November 2026?")[0] == "after"
