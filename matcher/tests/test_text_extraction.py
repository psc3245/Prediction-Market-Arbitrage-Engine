"""Pure text parsing: deadlines, numeric thresholds, team matchups, entities."""
from datetime import date
from unittest import mock

import pytest

import util.constants as constants
import util.text_extraction as te
from helpers import nlp


# ----------------------------------------------------------------------
# Deadlines
# ----------------------------------------------------------------------
@pytest.mark.parametrize("question, expected", [
    ("US-Iran Final Nuclear Deal by August 31, 2026?", ("by", "08-31-2026")),
    ("Will the Fed cut rates before September?", ("before", "09-01-2026")),
    ("Will the deal happen before September, having missed the August deadline?", ("before", "09-01-2026")),
    ("Will it happen by Oct. 15th, 2026?", ("by", "10-15-2026")),
    ("Will GPT-5.6 launch by July,31 2026?", ("by", "07-31-2026")),
    ("Will the vote happen before the thirty-first of August?", ("before", "08-31-2026")),
    ("Will X happen in 2027?", ("by", "12-31-2027")),
    ("Will the 2026 deal be finalized, extending the 2027 negotiation window?", ("by", "12-31-2026")),
    ("Will it happen by end of year, before December 2026?", ("before", "12-01-2026")),
])
def test_get_deadline(question, expected):
    qualifier, deadline, _ = te.get_deadline(question)
    assert (qualifier, deadline) == expected


@pytest.mark.parametrize("question", [
    "Will they win on the first attempt?",
    "Will Team A beat Team B in the championship?",
    "Will it happen before February 30, 2026?",
])
def test_no_deadline_when_there_is_no_real_date(question):
    assert te.get_deadline(question) is None


@pytest.mark.parametrize("question, expected", [
    ("Will the bill pass by unanimous vote after November 2026?", ("after", "11-01-2026")),
    ("Will the trade happen by Friday's deadline, after which talks resume, before December 2026?", ("before", "12-01-2026")),
    # Kalshi writes "title - sub title"; the qualifier in front of the date wins.
    ("WIll GTA6 be released by Nov 30, 2026 - Before December 2026", ("by", "11-30-2026")),
])
def test_qualifier_is_the_word_attached_to_the_date(question, expected):
    qualifier, deadline, _ = te.get_deadline(question)
    assert (qualifier, deadline) == expected


def test_this_month_rolls_over_the_year_in_december():
    with mock.patch("util.text_extraction.date") as mock_date:
        mock_date.today.return_value = date(2026, 12, 15)
        mock_date.side_effect = lambda *a, **kw: date(*a, **kw)
        _, deadline, _ = te.get_deadline("Will the announcement come this month?")
    assert deadline == "01-01-2027"


def test_this_year_means_the_end_of_the_current_year():
    _, deadline, _ = te.get_deadline("Will the US agree to a new Iranian deal this year?")
    assert deadline == f"12-31-{date.today().year}"


def test_explicit_years_are_not_limited_to_a_fixed_list():
    assert te.get_deadline("Will X happen by 2030?") is not None


@pytest.mark.parametrize("question", [
    "Will the Fed cut rates by 25 basis points in September 2026?",
    "Will China’s CPI increase by ≤0.4% in September 2026?",
    "Will the unemployment rate rise by 0.3 points in September 2026?",
])
def test_by_before_an_amount_is_not_a_deadline_qualifier(question):
    qualifier, deadline, _ = te.get_deadline(question)
    assert qualifier is None
    assert deadline == "09-01-2026"


@pytest.mark.parametrize("question, expected", [
    ("Will it happen by the end of December 2026?", "by"),
    ("Will it happen before October 15, 2026?", "before"),
])
def test_by_directly_in_front_of_a_date_still_qualifies_it(question, expected):
    assert te.get_deadline(question)[0] == expected


@pytest.mark.parametrize("question", [
    "Will Libya hold an election in September 2026?",
    "Will the baby be born in September 2026?",
])
def test_by_inside_another_word_is_not_a_qualifier(question):
    assert te.get_deadline(question)[0] is None


def test_a_bare_day_includes_that_day_but_a_bare_month_does_not():
    assert te.get_deadline("Will the Fed meet on October 28, 2026?")[0] == "by"
    assert te.get_deadline("Will X happen in October 2026?")[0] is None
    assert te.get_deadline("Will the announcement come this month?")[0] is None


@pytest.mark.parametrize("question", [
    "Will Netflix, Inc. (NFLX) hit (HIGH) $85 in October? - ↑ $85",
    "Will Apple (AAPL) hit (HIGH) $15 in October? - ↑ $15",
])
def test_a_price_after_a_month_is_not_a_day(question):
    assert te.get_deadline(question)[1].startswith("10-01-")


# ----------------------------------------------------------------------
# Numeric thresholds
# ----------------------------------------------------------------------
@pytest.mark.parametrize("question, expected", [
    ("Bitcoin price range on Oct 9, 2026? - $88,000 to 88,499.99", {(88000.0, "ge"), (88499.99, "le")}),
    ("Will the Republican Party hold between 190 and 194 House seats?", {(190.0, "ge"), (194.0, "le")}),
    ("Will Democrats win 246-249 House seats?", {(246.0, "ge"), (249.0, "le")}),
    ("Will the high temperature be 70-71° on Oct 9?", {(70.0, "ge"), (71.0, "le")}),
])
def test_range_bounds_are_extracted(question, expected):
    assert expected <= set(te.extract_numeric_thresholds(question))


@pytest.mark.parametrize("question", [
    "Will it happen by 12-31-2026?",
    "Who wins the 2025-26 Premier League?",
    "Will the Democratic Party win the PA-17 House seat?",
    "Will Spain win 2026 World Cup?",
])
def test_dates_seasons_codes_and_years_are_not_thresholds(question):
    assert te.extract_numeric_thresholds(question) == []


def test_comma_grouped_numbers_give_no_garbage_bounds():
    values = {v for v, _ in te.extract_numeric_thresholds("Bitcoin price range? - $88,000 to 88,499.99")}
    assert values == {88000.0, 88499.99}


@pytest.mark.parametrize("question, expected", [
    ("Will the Republican party hold exactly 56 Senate seats in the 120th Congress?", (56.0, "eq")),
    ("Will the Democratic Party hold 52 seats in the 120th Congress?", (52.0, None)),
    ("Will Donald Trump visit 5 countries before 2027?", (5.0, None)),
])
def test_count_style_thresholds_are_extracted(question, expected):
    assert expected in te.extract_numeric_thresholds(question)


@pytest.mark.parametrize("question, expected", [
    ("Will China's CPI increase by ≤0.4% over the period?", (0.4, "le")),
    ("Will GDP growth be >= 3%?", (3.0, "ge")),
    ("Will Bitcoin be < $90,000?", (90000.0, "lt")),
    ("Will CPI be > 0.4%?", (0.4, "gt")),
    ("Will unemployment be 4.5% or higher?", (4.5, "ge")),
    ("Will there be fewer than 3 cuts?", (3.0, "lt")),
    ("Will there be no more than 2 hikes?", (2.0, "le")),
    ("Will there be no fewer than 3 cuts?", (3.0, "ge")),
])
def test_direction_symbols_and_phrases(question, expected):
    assert expected in te.extract_numeric_thresholds(question)


@pytest.mark.parametrize("question, forbidden", [
    ("Will there be no more than 2 hikes?", (2.0, "gt")),
    ("Will there be no fewer than 3 cuts?", (3.0, "lt")),
])
def test_negated_comparatives_do_not_also_read_as_their_opposite(question, forbidden):
    assert forbidden not in te.extract_numeric_thresholds(question)


# ----------------------------------------------------------------------
# Team matchups
# ----------------------------------------------------------------------
CHIEFS_BILLS = {"kansas city chiefs", "buffalo bills"}


@pytest.mark.parametrize("question, expected", [
    ("Will the Kansas City Chiefs beat the Buffalo Bills?", CHIEFS_BILLS),
    ("Buffalo Bills vs Kansas City Chiefs: Winner?", CHIEFS_BILLS),
    ("Will the Chiefs beat the Bills?", CHIEFS_BILLS),
    ("KC vs BUF", CHIEFS_BILLS),
    ("WILL THE CHIEFS BEAT THE BILLS?", CHIEFS_BILLS),
    ("Will the Los Angeles Lakers beat the Boston Celtics?", {"los angeles lakers", "boston celtics"}),
    ("Will the Oilers beat the Bruins?", {"edmonton oilers", "boston bruins"}),
    ("St. Louis Blues vs. Boston Bruins", {"st louis blues", "boston bruins"}),
    # Ambiguous aliases are settled by the other team / by full names.
    ("Will the New York Giants beat the New York Jets?", {"new york giants", "new york jets"}),
    ("Will the Giants beat the Jets?", {"new york giants", "new york jets"}),
    ("Will the Panthers beat the Bills?", {"carolina panthers", "buffalo bills"}),
    ("BOS vs NYY", {"boston red sox", "new york yankees"}),
    ("Will the Celtics beat ATL?", {"boston celtics", "atlanta hawks"}),
])
def test_two_team_matchups(question, expected):
    assert set(te.check_professional_matchup(question)) == expected


@pytest.mark.parametrize("question", [
    "PHI vs DAL",  # NFL, NBA and NHL all have both teams: ambiguous from the text alone
    "Will the Kansas City Chiefs win the Super Bowl?",
    "Will the Lakers beat the Chiefs?",  # different leagues
    "Will the Chiefs, Bills and Ravens all make the playoffs?",
    "kc vs buf",  # lowercase abbreviations are ordinary words
    "WILL THE CHIEFS WIN MORE THAN TEN GAMES?",  # all caps must not turn "TEN" into a team
    "Will the Chiefs win more than ten games?",
    "Will the Bills win the Super Bowl, and was the trade worth it?",
])
def test_not_a_two_team_matchup(question):
    assert te.check_professional_matchup(question) is None


def test_team_key_ignores_order_and_case():
    expected = ("buffalo bills", "kansas city chiefs")
    assert te.normalize_teams_names(("Kansas City Chiefs", "Buffalo Bills")) == expected
    assert te.normalize_teams_names(("buffalo bills", "kansas city chiefs")) == expected


def test_normalize_text_drops_punctuation_inside_names():
    assert "st louis" in te.normalize_text("St. Louis Blues vs. Boston Bruins")


# ----------------------------------------------------------------------
# Entities and keywords
# ----------------------------------------------------------------------
def test_short_entities_are_found_and_empty_text_is_safe():
    assert te.get_candidates("Will the EU regulate AI this year?", nlp)
    assert te.get_candidates("", nlp) == []


def test_leftover_condition_text_has_no_noise_words():
    question = "Will the Fed cut interest rates before September?"
    rest = te.get_whats_left(question, te.get_deadline(question), te.get_candidates(question, nlp))
    assert not [w for w in rest if w in constants.NOISE_WORDS]


def test_noisy_single_word_keywords_are_gone():
    for question in ["Will the un-named bidder win?", "Will they link the accounts?",
                     "Will the dot-com bubble burst?", "Will he coin a phrase?"]:
        assert te.get_keyword_group_ids(question) == set()
