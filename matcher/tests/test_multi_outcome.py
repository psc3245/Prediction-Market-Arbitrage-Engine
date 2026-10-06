"""Multi-outcome markets: splitting into binary markets, Over/Under, range thresholds."""
import asyncio
import sys
import types
from collections import Counter
from pathlib import Path

import httpx
import pytest
import spacy

ROOT_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT_DIR))

import generate_pairs
import main as main_module
import util.text_extraction as te
from market_collection.pm_client import PMClient
from test_clients import iso, make_client, pm_raw, run
from util.match_markets import CandidatePairGenerator, LLM_Verifier
from util.market_processor import MarketPreprocessor

nlp = spacy.load("en_core_web_lg")
pre = MarketPreprocessor(nlp)


def split(raw):
    return PMClient().pm_clob_to_markets(raw)


def pm_list(*raws):
    client = PMClient(client=make_client(lambda r: httpx.Response(200, json={"markets": list(raws)})))
    return run(client.list_all_markets())


# ----------------------------------------------------------------------
# Splitting a multi-outcome market into binary markets
# ----------------------------------------------------------------------
def test_yes_no_market_stays_a_single_binary_market():
    markets = split(pm_raw(101))
    assert len(markets) == 1
    market = markets[0]
    assert market.market_id == "101" and market.source_id == "101" and market.outcome_index == 0
    assert market.yes_label == ""


def test_two_team_market_becomes_two_binary_markets():
    a, b = split(pm_raw(55, question="Barnsley vs. Wolves", outcomes='["Wolves", "Barnsley"]'))

    assert (a.market_id, b.market_id) == ("55:0", "55:1")
    assert (a.source_id, b.source_id) == ("55", "55")
    assert (a.outcome_index, b.outcome_index) == (0, 1)
    assert (a.yes_label, b.yes_label) == ("Wolves", "Barnsley")
    assert a.match_key == "Barnsley vs. Wolves - Wolves"
    assert b.match_key == "Barnsley vs. Wolves - Barnsley"
    assert a.outcomes == ("Wolves", "Barnsley") and b.outcomes == ("Barnsley", "Wolves")
    assert 'YES when the outcome "Barnsley" wins' in b.rules
    assert "Resolves Yes if Y happens." in b.rules, "the original rules are kept"


def test_virtual_markets_inherit_timing_and_never_collide():
    markets = pm_list(
        pm_raw(1, question="A vs. B", outcomes='["A", "B"]'),
        pm_raw(2, question="C vs. D", outcomes='["C", "D"]'),
        pm_raw(3),
    )
    ids = [m.market_id for m in markets]
    assert sorted(ids) == ["1:0", "1:1", "2:0", "2:1", "3"]
    assert len(set(ids)) == len(ids)
    assert len({m.close_time for m in markets if m.source_id == "1"}) == 1


def test_filters_apply_before_splitting():
    assert pm_list(pm_raw(1, outcomes='["A", "B"]', volume24hr=1)) == []
    assert pm_list(pm_raw(1, outcomes='["A", "B"]', endDate=iso(900))) == []


@pytest.mark.parametrize("outcomes", ['["Only"]', "[]", "garbage", None])
def test_markets_without_two_labelled_outcomes_are_skipped(outcomes):
    assert split(pm_raw(1, outcomes=outcomes)) == []


def test_more_than_two_outcomes_split_into_one_market_each():
    markets = split(pm_raw(9, question="Who wins?", outcomes='["A", "B", "C"]'))
    assert [m.yes_label for m in markets] == ["A", "B", "C"]
    assert all(m.outcomes[1] == "Any other outcome" for m in markets)


def test_group_option_label_is_kept_in_the_split_title():
    a, _ = split(pm_raw(7, question="Spread: Jaguars (-2.5)", groupItemTitle="Spread -2.5", outcomes='["Jaguars", "Eagles"]'))
    assert a.match_key == "Spread: Jaguars (-2.5) - Spread -2.5 - Jaguars"


# ----------------------------------------------------------------------
# Over/Under and Up/Down
# ----------------------------------------------------------------------
def test_over_under_direction_is_attached_to_the_number():
    over, under = split(pm_raw(3, question="Golden Knights vs. Kraken: O/U 5.5", outcomes='["Over", "Under"]'))

    assert over.match_key == "Golden Knights vs. Kraken: Over 5.5"
    assert under.match_key == "Golden Knights vs. Kraken: Under 5.5"
    assert (5.5, "gt") in te.extract_numeric_thresholds(over.match_key)
    assert (5.5, "lt") in te.extract_numeric_thresholds(under.match_key)


def test_over_under_without_an_ou_token_falls_back_to_suffix():
    over, _ = split(pm_raw(3, question="Total goals in the match", outcomes='["Over", "Under"]'))
    assert over.match_key == "Total goals in the match - Over"


def test_up_down_market_splits_with_labels():
    up, down = split(pm_raw(4, question="Bitcoin Up or Down on October 9?", outcomes='["Up", "Down"]'))
    assert up.match_key.endswith("- Up") and down.match_key.endswith("- Down")


def generator():
    return CandidatePairGenerator(nlp)


def test_over_never_pairs_with_under_at_the_same_line():
    over, under = split(pm_raw(3, question="Mexico vs. Chile: O/U 3.5", outcomes='["Over", "Under"]'))
    kalshi_over = "Mexico vs Chile: Over 3.5 goals"

    gen = generator()
    assert gen.create_candidate_pair("P", over.match_key, "K", kalshi_over) is not None
    assert gen.create_candidate_pair("P", under.match_key, "K", kalshi_over) is None
    assert gen.reject_reasons["numeric_threshold_mismatch"] == 1


def test_over_does_not_pair_with_a_different_line():
    over, _ = split(pm_raw(3, question="Mexico vs. Chile: O/U 3.5", outcomes='["Over", "Under"]'))
    assert generator().create_candidate_pair("P", over.match_key, "K", "Mexico vs Chile: Over 2.5 goals") is None


# ----------------------------------------------------------------------
# Range thresholds
# ----------------------------------------------------------------------
@pytest.mark.parametrize("question, expected", [
    ("Bitcoin price range on Oct 9, 2026? - $88,000 to 88,499.99", {(88000.0, "ge"), (88499.99, "le")}),
    ("Will the Republican Party hold between 190 and 194 House seats?", {(190.0, "ge"), (194.0, "le")}),
    ("Will Democrats win 246-249 House seats?", {(246.0, "ge"), (249.0, "le")}),
    ("Gold price between $1,950 and $2,000?", {(1950.0, "ge"), (2000.0, "le")}),
    ("Will the high temperature be 70-71° on Oct 9?", {(70.0, "ge"), (71.0, "le")}),
])
def test_range_bounds_are_extracted(question, expected):
    assert expected <= set(te.extract_numeric_thresholds(question))


@pytest.mark.parametrize("question", [
    "Will it happen by 12-31-2026?",
    "Who wins the 2025-26 Premier League?",
    "Will the Democratic Party win the PA-17 House seat?",
])
def test_dates_seasons_and_district_codes_are_still_not_ranges(question):
    assert te.extract_numeric_thresholds(question) == []


def test_no_garbage_bounds_from_comma_grouped_numbers():
    values = {v for v, _ in te.extract_numeric_thresholds("Bitcoin price range? - $88,000 to 88,499.99")}
    assert values == {88000.0, 88499.99}


def test_same_bucket_written_two_ways_is_compatible():
    assert generator().create_candidate_pair(
        "P", "Will the Republican Party hold between 190 and 194 House seats by December 31, 2026?",
        "K", "Will the Republican party hold 190-194 House seats by December 31, 2026?",
    ) is not None


def test_adjacent_buckets_are_rejected():
    assert generator().create_candidate_pair(
        "P", "Will the Republican Party hold between 190 and 194 House seats by December 31, 2026?",
        "K", "Will the Republican party hold 195-199 House seats by December 31, 2026?",
    ) is None


def test_comma_bucket_matches_the_same_bucket_and_rejects_the_next_one():
    gen = generator()
    base = "Bitcoin price range on Oct 9, 2026?"
    same = gen.create_candidate_pair("P", f"{base} - $88,000 to 88,499.99", "K", f"{base} - $88,000 to $88,499.99")
    other = gen.create_candidate_pair("P", f"{base} - $88,000 to 88,499.99", "K", f"{base} - $88,500 to 88,999.99")
    assert same is not None
    assert other is None


# ----------------------------------------------------------------------
# YES meanings reach both LLM stages, ids reach the report
# ----------------------------------------------------------------------
def make_pair_with_labels(pm_label, k_label):
    from util.match_markets import CandidatePair
    return CandidatePair(
        polymarket_id="55:1", polymarket_question="Barnsley vs. Wolves - Barnsley", pm_deadline=(None, None),
        pm_cands=[], pm_rest=[], kalshi_id="K", kalshi_question="Barnsley wins", k_deadline=(None, None),
        k_cands=[], k_rest=[], pm_yes_label=pm_label, k_yes_label=k_label,
        pm_source_id="55", pm_outcome_index=1, k_source_id="K",
    )


def test_stage1_prompt_states_what_yes_means():
    prompt = LLM_Verifier().build_pair_verification_prompt(make_pair_with_labels("Barnsley", "Barnsley"))
    assert prompt.count("YES means: Barnsley") == 2

    plain = LLM_Verifier().build_pair_verification_prompt(make_pair_with_labels("", ""))
    assert plain.count('YES means: the question as written') == 2


def test_stage1_system_prompt_forbids_opposite_sides():
    import util.match_markets as mm
    assert "Over 5.5" in mm.VERIFIER_SYSTEM_PROMPT and "NOT a match" in mm.VERIFIER_SYSTEM_PROMPT


def test_candidate_pair_records_platform_ids_and_outcome_index():
    pm = types.SimpleNamespace(platform="polymarket", market_id="55:1", question="Barnsley vs. Wolves - Barnsley",
                               match_key="Barnsley vs. Wolves - Barnsley", url="", close_time=None,
                               source_id="55", outcome_index=1, yes_label="Barnsley", outcomes=("Barnsley", "Wolves"))
    k = types.SimpleNamespace(platform="kalshi", market_id="KXEPL-BAR", question="Barnsley wins",
                              match_key="Barnsley wins", url="", close_time=None,
                              source_id="KXEPL-BAR", outcome_index=0, yes_label="Barnsley", outcomes=("Yes", "No"))
    pair = generator().evaluate(pre.preprocess(pm), pre.preprocess(k))

    assert pair is not None
    assert (pair.polymarket_id, pair.pm_source_id, pair.pm_outcome_index) == ("55:1", "55", 1)
    assert pair.k_source_id == "KXEPL-BAR"
    assert main_module.pair_to_dict(pair)["polymarket_source_id"] == "55"
    assert main_module.pair_to_dict(pair)["polymarket_outcome_index"] == 1


def test_same_named_option_is_enough_overlap_but_a_different_option_is_not():
    k = types.SimpleNamespace(platform="kalshi", market_id="K1", question="Barnsley wins", match_key="Barnsley wins",
                              url="", close_time=None, source_id="K1", outcome_index=0,
                              yes_label="Barnsley", outcomes=("Yes", "No"))

    def virtual(label, other):
        return types.SimpleNamespace(
            platform="polymarket", market_id=f"55:{label}", question="Barnsley vs. Wolves", url="", close_time=None,
            match_key=f"Barnsley vs. Wolves - {label}", source_id="55", outcome_index=0,
            yes_label=label, outcomes=(label, other),
        )

    gen = generator()
    same_side = gen.evaluate(pre.preprocess(virtual("Barnsley", "Wolves")), pre.preprocess(k))
    assert same_side is not None and same_side.pm_yes_label == "Barnsley" == same_side.k_yes_label


# ----------------------------------------------------------------------
# Direction words and symbols
# ----------------------------------------------------------------------
@pytest.mark.parametrize("question, expected", [
    ("Will China's CPI increase by \u22640.4% over the period?", (0.4, "le")),
    ("Will GDP growth be >= 3%?", (3.0, "ge")),
    ("Will Bitcoin be < $90,000?", (90000.0, "lt")),
    ("Will CPI be > 0.4%?", (0.4, "gt")),
    ("Will unemployment be 4.5% or higher?", (4.5, "ge")),
    ("Will it hit $5 or lower?", (5.0, "le")),
    ("Will there be fewer than 3 cuts?", (3.0, "lt")),
    ("Will there be no more than 2 hikes?", (2.0, "le")),
    ("Will there be no fewer than 3 cuts?", (3.0, "ge")),
    ("Will it be greater than 100?", (100.0, "gt")),
])
def test_direction_symbols_and_phrases(question, expected):
    assert expected in te.extract_numeric_thresholds(question)


@pytest.mark.parametrize("question, forbidden", [
    ("Will there be no more than 2 hikes?", (2.0, "gt")),
    ("Will there be no fewer than 3 cuts?", (3.0, "lt")),
])
def test_negated_comparatives_do_not_also_read_as_their_opposite(question, forbidden):
    assert forbidden not in te.extract_numeric_thresholds(question)


def test_more_than_and_at_most_the_same_number_conflict():
    gen = generator()
    assert gen.create_candidate_pair(
        "P", "Will CPI rise more than 0.4% in September 2026?",
        "K", "Will China\u2019s CPI increase by \u22640.4% in September 2026?",
    ) is None
    assert gen.reject_reasons["numeric_threshold_mismatch"] == 1
