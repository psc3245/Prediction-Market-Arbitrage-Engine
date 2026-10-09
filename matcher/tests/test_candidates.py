"""Deterministic candidate generation (no LLM): deadline windows, rejection rules, blocking index."""
import pytest

import main as main_module
import util.text_extraction as te
from helpers import new_generator, pre, processed, raw
from util.market_processor import LookupTable
from util.match_markets import same_deadline_window

gen = new_generator()


def candidates_of(table, market):
    """Markets the blocking step surfaces for `market`, best first."""
    return [row[-1] for row in table.sorted_lookup_by_market(market)]


def accepts(q1, q2):
    return new_generator().create_candidate_pair("PM1", q1, "K1", q2) is not None


def rejection_reason(q1, q2):
    """The reject reason counted for the pair, or None when it is accepted."""
    generator = new_generator()
    if generator.create_candidate_pair("PM1", q1, "K1", q2) is not None:
        return None
    return next(reason for reason, count in generator.reject_reasons.items() if count)


# ----------------------------------------------------------------------
# Deadline windows: "by X" includes X, "before X" does not, no tolerance
# ----------------------------------------------------------------------
def deadlines_agree(q1, q2):
    d1, d2 = te.get_deadline(q1), te.get_deadline(q2)
    assert d1 is not None and d2 is not None, (d1, d2)
    return gen.deadlines_match(d1[0], d1[1], d2[0], d2[1])


@pytest.mark.parametrize("q1, q2", [
    ("Will X happen before January 1, 2027?", "Will X happen by December 31, 2026?"),
    ("Will X happen by October 31, 2026?", "Will X happen before November 1, 2026?"),
    ("Will X happen in 2026?", "Will X happen by December 31, 2026?"),
    ("Will X happen before October?", "Will X happen by September 30, 2026?"),
    ("Will X happen by December 31, 2026?", "Will X happen by December 31, 2026?"),
])
def test_windows_ending_on_the_same_day_match(q1, q2):
    assert deadlines_agree(q1, q2)
    assert deadlines_agree(q2, q1), "the comparison is symmetric"


@pytest.mark.parametrize("q1, q2", [
    ("Will X happen before January 1, 2027?", "Will X happen before December 31, 2026?"),
    ("Will X happen by November 1, 2026?", "Will X happen before November 1, 2026?"),
    ("Will X happen by August 5, 2026?", "Will X happen by August 6, 2026?"),
    ("Will X happen by December 31, 2026?", "Will X happen before December 31, 2026?"),
])
def test_windows_one_day_apart_do_not_match(q1, q2):
    assert not deadlines_agree(q1, q2)
    assert not deadlines_agree(q2, q1)


@pytest.mark.parametrize("q1, q2, expected", [
    ("Will it happen before September 2, 2026?", "Will it happen after August 30, 2026?", True),
    ("Will it happen by August 31, 2026?", "Will it happen after August 30, 2026?", True),
    ("Will it happen before June 2026?", "Will it happen after June 2026?", False),
])
def test_before_and_after_windows_match_only_when_they_overlap(q1, q2, expected):
    assert deadlines_agree(q1, q2) is expected


@pytest.mark.parametrize("d1, d2, expected", [
    (("by", "12-31-2026"), ("before", "01-01-2027"), True),
    (("by", "12-31-2026"), ("by", "12-31-2026"), True),
    (("after", "08-30-2026"), ("after", "08-30-2026"), True),
    (("before", "12-31-2026"), ("before", "01-01-2027"), False),
    (("by", "12-31-2026"), ("before", "12-31-2026"), False),
    (("before", "09-02-2026"), ("after", "08-30-2026"), False),  # overlapping is not the same window
    (None, ("by", "12-31-2026"), False),
    ((None, None), ("by", "12-31-2026"), False),
    (("by", "garbage"), ("by", "12-31-2026"), False),
])
def test_same_deadline_window(d1, d2, expected):
    assert same_deadline_window(d1, d2) is expected
    assert same_deadline_window(d2, d1) is expected


def test_deadline_comparison_never_raises_on_bad_dates():
    assert gen.deadlines_match("by", "10-85-2026", "by", "10-01-2026") is False


# ----------------------------------------------------------------------
# Accept / reject gate
# ----------------------------------------------------------------------
@pytest.mark.parametrize("q1, q2, expected", [
    ("US-Iran Final Nuclear Deal by August 31, 2026?", "Will the US agree to a new Iranian nuclear deal before September?", True),
    ("GPT-5.6 released by July 31, 2026?", "Will OpenAI release GPT-5.6 before Aug 1, 2026?", True),
    ("Will Erling Haaland win the Silver Ball at the 2026 FIFA World Cup?",
     "Will Erling Haaland lead FIFA World Cup in Goals for the 2026 World Cup Full Tournament?", True),
    ("Will Messi win the Golden Ball?", "Will Lionel Messi be named tournament MVP?", True),
    ("US-Iran Final Nuclear Deal by June 30, 2026?", "Will the US agree to a new Iranian nuclear deal before August 13?", False),
    ("Will the announcement come before June 2026?", "Will the announcement come after June 2026?", False),
    ("Will Bitcoin hit $150k before October?", "Will Cristiano Ronaldo win the Golden Ball before October?", False),
    ("Will Messi retire before the 2026 World Cup?", "Will Messi retire?", False),
])
def test_candidate_gate(q1, q2, expected):
    assert accepts(q1, q2) is expected


def test_accepted_pair_carries_both_ids_and_entities():
    pair = new_generator().create_candidate_pair(
        "2633430", "US-Iran Final Nuclear Deal by August 31, 2026?",
        "KXUSAIRANAGREEMENT-27-26SEP", "Will the US agree to a new Iranian nuclear deal before September?",
    )
    assert (pair.polymarket_id, pair.kalshi_id) == ("2633430", "KXUSAIRANAGREEMENT-27-26SEP")
    assert pair.pm_cands and pair.k_cands


def test_merz_before_jan_1_is_not_paired_with_before_dec_31():
    generator = new_generator()
    assert generator.create_candidate_pair(
        "665513", "Friedrich Merz out as Chancellor of Germany before December 31, 2026?",
        "KXLEADERSOUT-27JAN01-FMERCGER", "Will Friedrich Merz leave Chancellor of Germany before Jan 1, 2027?",
    ) is None
    assert generator.reject_reasons["deadline_mismatch"] == 1


def test_real_pairs_from_the_first_run_still_match():
    assert accepts("GTA VI released by November 30?", "WIll GTA6 be released by Nov 30, 2026? - Before December 2026")
    assert accepts("Will Nicolas Maduro be the leader of Venezuela end of 2026?",
                   "Will Nicolas Maduro be the head of state of Venezuela on Dec 31, 2026?")
    assert accepts("Will the Fed cut rates by 25 basis points in September 2026?",
                   "Will the Federal Reserve cut interest rates by 25 bps in September 2026?")


def test_double_negation_is_not_the_same_as_single_negation():
    single = "Will the merger fail to close by December 2026?"
    double = "Will the merger not fail to close by December 2026?"
    assert te.negation_parity(single) != te.negation_parity(double)
    assert not accepts(single, double)


# ----------------------------------------------------------------------
# Team matchups
# ----------------------------------------------------------------------
@pytest.mark.parametrize("k_q, pm_q", [
    ("KC vs BUF", "Will the Chiefs beat the Bills?"),
    ("BUF vs KC", "Will the Chiefs beat the Bills?"),
    ("BOS vs NYY", "Will the Red Sox beat the Yankees?"),
])
def test_same_matchup_becomes_a_candidate_even_without_shared_entities(k_q, pm_q):
    assert accepts(pm_q, k_q)


@pytest.mark.parametrize("q1, q2, reason", [
    ("Will the Chiefs beat the Bills?", "Will the Chiefs beat the Ravens?", "team_mismatch"),
    ("KC vs BUF", "KC vs DEN", "team_mismatch"),
    ("KC vs BUF", "Will the Chiefs win the Super Bowl?", "one_side_missing_team"),
    ("Will the Lakers beat the Celtics?", "Will the Chiefs beat the Bills?", "team_mismatch"),
])
def test_different_matchup_is_rejected_with_reason(q1, q2, reason):
    assert rejection_reason(q1, q2) == reason


def test_single_team_futures_still_pair_up():
    assert accepts("Will the Chiefs win the Super Bowl?", "Kansas City Chiefs to win the Super Bowl?")


def test_preprocess_flags_only_true_two_team_games():
    game = processed("kalshi", "K1", "Kansas City Chiefs vs Buffalo Bills: Winner?")
    future = processed("kalshi", "K2", "Will the Kansas City Chiefs win the Super Bowl?")
    assert set(game.professional_matchup) == {"kansas city chiefs", "buffalo bills"}
    assert future.professional_matchup is None


# ----------------------------------------------------------------------
# Keyword groups: a weak group (award, election, ...) alone is not overlap
# ----------------------------------------------------------------------
def test_weak_group_needs_a_shared_entity():
    assert accepts("Will Erling Haaland win the Silver Ball at the World Cup?", "Will Haaland claim the Silver Ball this tournament?")
    assert not accepts("Will Kylian Mbappe win the Ballon d'Or?", "Will Lamine Yamal win the Ballon d'Or?")
    assert rejection_reason(
        "Will Mary Peltola win the Alaska governor election?", "Will Iran hold a presidential election?",
    ) == "no_entity_or_keyword_overlap"


# ----------------------------------------------------------------------
# Numeric thresholds
# ----------------------------------------------------------------------
@pytest.mark.parametrize("q1, q2", [
    ("Will Bitcoin be above $100k by December 31, 2026?", "Will Bitcoin be above $150k by December 31, 2026?"),
    ("Will Erling Haaland score 9+ goals at the 2026 World Cup?", "Will Erling Haaland score 5+ goals at the 2026 World Cup?"),
    ("Will the Chiefs beat the Bills by more than 3.5 points?", "Will the Chiefs beat the Bills by more than 6.5 points?"),
    # same number, opposite or off-by-one condition
    ("Will Bitcoin be above $150k by December 31, 2026?", "Will Bitcoin be below $150k by December 31, 2026?"),
    ("Will Erling Haaland score 9+ goals at the 2026 World Cup?", "Will Erling Haaland score more than 9 goals at the 2026 World Cup?"),
    ("Will CPI rise more than 0.4% in September 2026?", "Will China’s CPI increase by ≤0.4% in September 2026?"),
])
def test_different_numeric_conditions_are_rejected(q1, q2):
    assert rejection_reason(q1, q2) == "numeric_threshold_mismatch"


@pytest.mark.parametrize("q1, q2", [
    ("Will Bitcoin hit $150k before October?", "Will Bitcoin reach $150,000 by September 30, 2026?"),
    ("Will Bitcoin hit $150k before October?", "Will Bitcoin hit 150000 before October?"),
    ("Will Erling Haaland score 9+ goals at the 2026 World Cup?", "Will Erling Haaland score 9 or more goals at the 2026 World Cup?"),
    ("Will Erling Haaland score 9+ goals at the 2026 World Cup?", "Will Erling Haaland score at least 9 goals at the 2026 World Cup?"),
])
def test_equivalent_numeric_phrasing_is_accepted(q1, q2):
    assert accepts(q1, q2)


def test_a_threshold_on_one_side_only_is_rejected():
    assert rejection_reason(
        "Will Bitcoin hit $150k before October?", "Will Bitcoin reach a new all-time high before October?",
    ) == "numeric_one_side_only"
    assert rejection_reason(
        "Will the Democratic Party win the PA-17 House seat? - Chris Deluzio (D)",
        "Will the Democratic party win 246-249 House seats in the 120th Congress?",
    ) == "numeric_one_side_only"


def test_the_same_range_on_both_sides_is_accepted():
    assert accepts("Will Democrats win 246-249 House seats in the 120th Congress?",
                   "Will the Democratic party win 246-249 House seats in the 120th Congress?")


def test_buckets_are_compared_by_their_bounds():
    base = "Will the Republican {} House seats by December 31, 2026?"
    assert accepts(base.format("Party hold between 190 and 194"), base.format("party hold 190-194"))
    assert not accepts(base.format("Party hold between 190 and 194"), base.format("party hold 195-199"))


def test_over_never_pairs_with_under_at_the_same_line():
    assert accepts("Mexico vs. Chile: Over 3.5", "Mexico vs Chile: Over 3.5 goals")
    assert rejection_reason("Mexico vs. Chile: Under 3.5", "Mexico vs Chile: Over 3.5 goals") == "numeric_threshold_mismatch"
    assert not accepts("Mexico vs. Chile: Over 3.5", "Mexico vs Chile: Over 2.5 goals")


# ----------------------------------------------------------------------
# Blocking index (LookupTable)
# ----------------------------------------------------------------------
def table_of(*markets):
    table = LookupTable()
    for market in markets:
        table.add(market)
    return table


def test_blocking_surfaces_abbreviation_title_for_full_name_title():
    k = processed("kalshi", "K1", "KC vs BUF")
    p = processed("polymarket", "P1", "Will the Kansas City Chiefs beat the Buffalo Bills?")
    table = table_of(k, p)
    assert p in candidates_of(table, k)
    assert k in candidates_of(table, p)


def test_blocking_ranks_same_matchup_above_shared_entity_only():
    k = processed("kalshi", "K1", "Kansas City Chiefs vs Buffalo Bills: Winner?")
    same_game = processed("polymarket", "P1", "Will the Chiefs beat the Bills?")
    futures = processed("polymarket", "P2", "Will the Kansas City Chiefs win the Super Bowl?")
    assert candidates_of(table_of(k, same_game, futures), k)[0] == same_game


def test_blocking_does_not_surface_unrelated_or_same_platform_markets():
    k1 = processed("kalshi", "K1", "Kansas City Chiefs vs Buffalo Bills: Winner?")
    k2 = processed("kalshi", "K2", "Buffalo Bills vs Kansas City Chiefs: Spread")
    other = processed("polymarket", "P1", "Will the Ravens beat the Bengals?")
    found = candidates_of(table_of(k1, k2, other), k1)
    assert other not in found and k2 not in found


def test_blocking_ignores_weak_groups_unless_an_entity_is_shared():
    iran = processed("kalshi", "K1", "Will Iran hold a presidential election before 2027?")
    others = [
        processed("polymarket", "P1", "Will Olivia Chow win the Toronto mayoral election?"),
        processed("polymarket", "P2", "Will Lula win the Brazilian presidential election?"),
    ]
    same = processed("polymarket", "P3", "Will Iran hold a presidential election in 2026?")
    found = candidates_of(table_of(iran, *others, same), iran)
    assert found == [same]


def test_award_markets_do_not_block_on_the_award_alone():
    k = processed("kalshi", "K1", "Will Lamine Yamal win the Ballon d'Or?")
    p = processed("polymarket", "P1", "Will Kylian Mbappe win the Ballon d'Or?")
    assert not table_of(k, p).sorted_lookup_by_market(k)


# ----------------------------------------------------------------------
# evaluate() on virtual (multi-outcome) markets
# ----------------------------------------------------------------------
def test_candidate_pair_records_platform_ids_and_outcome_index():
    pm = raw("polymarket", "55:1", "Barnsley vs. Wolves - Barnsley", source_id="55", outcome_index=1,
             yes_label="Barnsley", outcomes=("Barnsley", "Wolves"))
    k = raw("kalshi", "KXEPL-BAR", "Barnsley wins", source_id="KXEPL-BAR", outcome_index=0, yes_label="Barnsley")
    pair = gen.evaluate(pre.preprocess(pm), pre.preprocess(k))

    assert pair is not None
    assert (pair.polymarket_id, pair.pm_source_id, pair.pm_outcome_index) == ("55:1", "55", 1)
    assert pair.pm_yes_label == pair.k_yes_label == "Barnsley"
    assert main_module.pair_to_dict(pair)["polymarket_source_id"] == "55"
    assert main_module.pair_to_dict(pair)["polymarket_outcome_index"] == 1
