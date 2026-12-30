"""Single-game markets: reading the game out of the rules, and refusing anything but the same bet."""
import datetime

import pytest

import util.games as games
import util.text_extraction as te
from helpers import new_generator, processed
from util.games import parse_game

NFL_K = "the New York G vs Dallas Pro Football game originally scheduled for Jan 3, 2027"
NFL_P = "the NY Giants vs DAL Cowboys professional football game scheduled for January 3, 2027"
CBB_K = "the UIC vs Murray St. men's college basketball game originally scheduled for Dec 29, 2026"
CBB_P = "the UIC vs Murray State men's college basketball game scheduled for December 29, 2026"

EPL_K = "the Arsenal vs Ipswich Town professional EPL soccer game originally scheduled for Jan 2, 2027"
EPL_P = "the Arsenal FC vs Ipswich Town FC Premier League match scheduled for January 2, 2027"


def reason(kalshi, pm, k_label="", p_label=""):
    return games.compare_games(parse_game(pm, p_label), parse_game(kalshi, k_label))


@pytest.mark.parametrize("rules, expected", [
    ("If X happens in St. Louis, then the market resolves to Yes. More.", "X happens in St. Louis"),
    ("If X is above 5.22%, the market resolves to Yes.", "X is above 5.22%"),
    ("This market will settle to Yes if X beats St. Louis by 2.5. Outcome from Y.", "X beats St. Louis by 2.5"),
    ("Something else entirely.", None),
    (None, None),
])
def test_condition(rules, expected):
    assert games.condition(rules) == expected


def test_game_key_keeps_a_condition_that_follows_the_date():
    game = "the Detroit vs Chicago Pro Football game originally scheduled for Jan 3, 2027"
    phrase = game.replace("originally ", "")
    assert games.game_key(f"If {game} goes to overtime, then the market resolves to Yes.") == f"goes to overtime in {phrase}"
    assert games.game_key(f"If Detroit wins {game} at 1:00 PM EST, then the market resolves to Yes.") == f"Detroit wins {game}"


def test_parse_game_reads_teams_date_and_side():
    game = parse_game(f"Dallas wins {NFL_K}")
    assert game.pro_teams == ("new york giants", "dallas cowboys")
    assert game.day == datetime.date(2027, 1, 3) and game.sport == "football"
    assert game.subject == 1 and game.period == ""


@pytest.mark.parametrize("kalshi, pm", [
    (f"Dallas wins {NFL_K}", f"Dallas Cowboys wins {NFL_P}"),
    (f"Dallas wins by more than 9.5 points in {NFL_K}", f"Dallas Cowboys wins by over 9.5 points in {NFL_P}"),
    (f"New York G and Dallas collectively score more than 50.5 points in {NFL_K}",
     f"NY Giants and DAL Cowboys combine for over 50.5 points in {NFL_P}"),
    (f"over 63.5 total points are scored in the 1st half of {CBB_K}",
     f"UIC and Murray State combine for over 63.5 points in the first half of {CBB_P}"),
    (f"Murray St. wins {CBB_K}", f"Murray State wins {CBB_P}"),
    (f"Ipswich Town wins {EPL_K}", f"Will Ipswich Town FC win against Arsenal FC in {EPL_P}"),
])
def test_same_bet_is_compatible(kalshi, pm):
    assert reason(kalshi, pm) is None
    pair = new_generator().evaluate(pm=processed("polymarket", "P", pm), k=processed("kalshi", "K", kalshi))
    assert pair is not None


@pytest.mark.parametrize("kalshi, pm, expected", [
    (f"Dallas wins {NFL_K}", f"NY Giants wins {NFL_P}", "game_side_mismatch"),
    (f"Dallas wins {NFL_K}", f"Dallas Cowboys wins {NFL_P.replace('January 3', 'January 4')}", "different_game"),
    (f"UIC wins {CBB_K}", f"UIC wins {CBB_P.replace('Murray State', 'Murray')}", "different_game"),
    (f"UIC wins {CBB_K}", f"UIC wins {CBB_P.replace(' men', ' women')}", "different_game"),
    (f"UIC wins {CBB_K}", f"UIC wins {CBB_P.replace('basketball', 'football')}", "different_game"),
    (f"UIC wins the 1st half of {CBB_K}", f"UIC wins {CBB_P}", "game_period_mismatch"),
    (f"UIC wins by over 2.5 points in {CBB_K}", f"UIC scores over 2.5 points in {CBB_P}", "game_measure_mismatch"),
    (f"Dallas scores over 2.5 points in {NFL_K}", f"DAL Cowboys scores over 2.5 touchdowns in {NFL_P}", "game_measure_mismatch"),
    (f"UIC scores over 70.5 points in {CBB_K}", f"UIC and Murray State combine for over 70.5 points in {CBB_P}", "game_side_mismatch"),
    (f"Dallas wins {NFL_K}", "Will Dallas win the Super Bowl?", "one_side_not_a_game"),
    (f"the result is a 2-2 draw in {EPL_K}", f"the score is 3-2 in {EPL_P}", "game_measure_mismatch"),
    (f"Arsenal and Ipswich Town both score a goal in {EPL_K}", f"Will Ipswich Town FC win against Arsenal FC in {EPL_P}", "game_side_mismatch"),
    (f"Dak Prescott records 2+ touchdowns in {NFL_K}", f"Malik Nabers records 2 or more touchdowns in {NFL_P}", "game_player_mismatch"),
    (f"Dallas and New York G tie in the 1st half and Dallas wins the full game in {NFL_K}",
     f"the score is tied at halftime and DAL Cowboys wins {NFL_P}", "game_combined_condition"),
])
def test_different_bets_are_rejected(kalshi, pm, expected):
    assert reason(kalshi, pm) == expected


@pytest.mark.parametrize("a, b, same", [
    ("Michigan St.", "Michigan State", True),
    ("Michigan", "Michigan State", False),
    ("Miami (FL)", "Miami (OH)", False),
    ("Texas A&M", "Texas", False),
    ("St. John's", "Saint John's", True),
    ("Kentucky", "Western Kentucky", False),
    ("Loyola Marymount", "Loyola Chicago", False),
    ("Getafe La Liga match", "Athletic Club La Liga match", False),
    ("Getafe La Liga match", "Getafe CF La Liga match", True),
    ("Michigan State", "Michigan State", True),
])
def test_same_team(a, b, same):
    assert games.same_team(a, b) is same


@pytest.mark.parametrize("kalshi, pm, by_rule", [
    (f"Dallas wins {NFL_K}", f"Dallas Cowboys wins {NFL_P}", True),
    (f"Dallas wins by more than 9.5 points in {NFL_K}", f"Dallas Cowboys wins by over 9.5 points in {NFL_P}", True),
    (f"Dallas scores over 9.5 points in {NFL_K}", f"DAL Cowboys scores over 9.5 points in {NFL_P}", True),
    (f"over 63.5 total points are scored in the 1st half of {CBB_K}",
     f"UIC and Murray State combine for over 63.5 points in the first half of {CBB_P}", True),
    # Same kind, other number, side or period.
    (f"Dallas wins by more than 9.5 points in {NFL_K}", f"Dallas Cowboys wins by over 8.5 points in {NFL_P}", False),
    (f"Dallas wins {NFL_K}", f"NY Giants wins {NFL_P}", False),
    (f"Dallas wins the 1st half of {NFL_K}", f"Dallas Cowboys wins {NFL_P}", False),
    # Compatible, but left to the model: overtime, unknown wording, team names that only partly agree.
    (f"over 50.5 total points are scored in the 2nd half of {CBB_K}",
     f"UIC and Murray State combine for over 50.5 points in the second half of {CBB_P}", False),
    (f"Dallas wins and never trails in {NFL_K}", f"Dallas Cowboys wins {NFL_P}", False),
    (f"UIC wins {CBB_K}", f"UIC wins {CBB_P.replace('Murray State', 'Murray State Racers')}", False),
    (f"Ipswich Town wins {EPL_K}", f"Will Ipswich Town FC win against Arsenal FC in {EPL_P}", False),
])
def test_only_identical_standard_bets_skip_the_model(kalshi, pm, by_rule):
    assert bool(games.same_standard_bet(parse_game(pm), parse_game(kalshi))) is by_rule


def test_a_player_label_with_a_team_in_it_is_not_the_team():
    team = f"Dallas scores the first touchdown in {NFL_K}"
    player = f"Will Dak Prescott score the first Dallas Cowboys touchdown in {NFL_P}"
    assert reason(team, player, "Dallas", "Dak Prescott Dallas Cowboys") == "game_side_mismatch"


def test_short_name():
    assert games.short_name(f"Murray St. wins the 1st half of {CBB_K}") == "Murray St. wins the 1st half of (UIC vs Murray St., Dec 29)"


# ----------------------------------------------------------------------
# Price markets and numbers
# ----------------------------------------------------------------------
def evaluate(kalshi, pm, k_extra=None, p_extra=None):
    generator = new_generator()
    pair = generator.evaluate(pm=processed("polymarket", "P", pm, **(p_extra or {})), k=processed("kalshi", "K", kalshi, **(k_extra or {})))
    return pair, generator.reject_reasons


def test_minus_signs_are_kept():
    assert {v for v, _ in te.extract_numeric_thresholds("CPI - Above -0.1%")} == {-0.1}
    assert {v for v, _ in te.extract_numeric_thresholds("CPI - Above 0.1%")} == {0.1}
    pair, reasons = evaluate("Will CPI rise in December 2026? - Above 0.1%", "CPI in December 2026 - Above -0.1%")
    assert pair is None and reasons["numeric_threshold_mismatch"] == 1


def test_a_range_is_not_a_threshold():
    pair, reasons = evaluate("Bitcoin price on Dec 30, 2026? - $46,500 or above",
                             "the price of Bitcoin is between $46,500 and $46,749.99 at 5:00PM ET on Dec 30, 2026")
    assert pair is None and reasons["range_vs_threshold"] + reasons["numeric_threshold_mismatch"] == 1


@pytest.mark.parametrize("hour, accepted", [(22, True), (17, False)])
def test_price_markets_must_settle_at_the_same_time(hour, accepted):
    at = lambda h: datetime.datetime(2026, 12, 30, h, tzinfo=datetime.timezone.utc)
    pair, reasons = evaluate(
        "Bitcoin price on Dec 30, 2026? - $50,750 or above", "Bitcoin price at 5:00PM ET on Dec 30, 2026 - $50,750 or above",
        {"close_time": at(22)}, {"settles_at": at(hour)},
    )
    assert (pair is not None) is accepted
    assert reasons["settlement_time_mismatch"] == (not accepted)


def test_month_without_a_year_is_the_next_one():
    assert te.get_deadline("Fed Decision in January")[1] == "01-01-2027"
    assert te.get_deadline("Fed Decision in September")[1] == "09-01-2026"
