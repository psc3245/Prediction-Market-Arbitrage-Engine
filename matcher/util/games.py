"""Single-game markets ("Michigan St. wins by over 35.5 points").

Platforms title these markets without naming the game, and spell teams differently
("Milwaukee" / "MIL Bucks"). Both name the game in the first sentence of the rules:
"... in the <A> vs <B> <sport> game scheduled for <date>". The clients build the match
key from that sentence, and parse_game() reads it back so that games are compared as
structured facts (teams, date, period, side) instead of by loose word overlap.
"""
import re
from dataclasses import dataclass
from datetime import date, datetime
from functools import lru_cache

import util.constants as constants
from util.text_extraction import normalize_text

_DATE = r"[A-Z][a-z]{2,8}\.? \d{1,2}, \d{4}"

# The game phrase: the last "the" before "vs" opens it, the date closes it.
_GAME = re.compile(
    rf"\bthe (?P<phrase>(?P<a>(?:(?!\bthe\b).)+?) vs\.? (?P<rest>(?:(?! vs\.? ).)+?)) "
    rf"(?:originally )?scheduled for (?P<date>{_DATE})",
    re.DOTALL,
)
# Where the second team's name ends and the description of the game begins.
_AFTER_TEAM = re.compile(
    r"\s+(?:men's|women's|professional|pro|college|nhl|nba|nfl|mlb|wnba|mls|epl)\b.*$", re.IGNORECASE | re.DOTALL,
)
# Kalshi: "If X, then the market resolves to Yes." Polymarket US: "This market will settle to Yes if X."
_CONDITIONS = (
    re.compile(r"^\s*if (?P<condition>.+?),?\s+(?:then )?the market resolves to yes\b", re.IGNORECASE | re.DOTALL),
    re.compile(
        r"^\s*this market will (?:settle|resolve) to [\"\u201c]?yes[\"\u201d]? if (?P<condition>.+?)"
        # The sentence ends at a full stop, but not at the one in "St. Louis" or "A vs. B".
        r"(?<!\bst)(?<!\bvs)(?<!\bjr)(?<!\bsr)(?<!\bmt)(?<!\bdr)(?<!\b[a-z])\.(?:\s|$)",
        re.IGNORECASE | re.DOTALL,
    ),
)

_SPORTS = ("basketball", "football", "baseball", "hockey", "soccer", "tennis", "cricket")
_LEAGUES = (
    (re.compile(r"\b(?:nba|pro(?:fessional)? basketball)\b", re.I), constants.NBA_TEAMS),
    (re.compile(r"\b(?:nfl|pro(?:fessional)? football)\b", re.I), constants.NFL_TEAMS),
    (re.compile(r"\b(?:mlb|pro(?:fessional)? baseball)\b", re.I), constants.MLB_TEAMS),
    (re.compile(r"\b(?:nhl|pro(?:fessional)? hockey)\b", re.I), constants.NHL_TEAMS),
)

_ORDINALS = {"first": "1", "second": "2", "third": "3", "fourth": "4", "fifth": "5"}
_PERIOD = re.compile(
    r"\b(?:(?P<n>\d|first|second|third|fourth|fifth)(?:st|nd|rd|th)?[ -]?(?P<unit>half|quarter|period|set|inning|h|q|p)"
    r"|(?P<unit2>set|quarter|period|inning|game|map) (?P<n2>\d))\b",
    re.IGNORECASE,
)

# Words that make a different school or club: "Michigan" is not "Michigan State".
_QUALIFIERS = {
    "state", "tech", "am", "north", "south", "east", "west", "northern", "southern", "eastern", "western",
    "central", "city", "united", "christian", "international",
}
_TEAM_NOISE = {"fc", "cf", "afc", "sc", "ac", "the", "of", "university", "w", "de", "st", "saint"}


@dataclass(frozen=True)
class Game:
    teams: tuple[str, str]
    # Full pro team names when both teams are known, else None.
    pro_teams: tuple[str, str] | None
    day: date
    sport: str | None
    womens: bool
    period: str
    # The part of the key in front of the game phrase: what has to happen.
    statement: str
    # Which of `teams` YES is about (0 / 1), None for the whole game or a player.
    subject: int | None


def condition(rules: str) -> str | None:
    """X from "This market will settle to Yes if X." or "If X, then the market resolves to Yes."."""
    for pattern in _CONDITIONS:
        match = pattern.match(rules or "")
        if match:
            return " ".join(match.group("condition").split())
    return None


def game_phrase(text: str) -> str | None:
    """'the A vs B <sport> game scheduled for Dec 29, 2026', or None when no dated game is named."""
    match = _GAME.search(text or "")
    if not match:
        return None
    return f"the {' '.join(match.group('phrase').split())} scheduled for {match.group('date')}"


# What may follow the date without changing the bet: the start time and how regular time is counted.
_TIME_NOTE = re.compile(
    r"^\s*(?:at \d{1,2}(?::\d\d)? ?[AP]M(?: [A-Z]{2,3})?)?\s*(?:\(as of the listing[^)]*\))?"
    r"\s*(?:after 90 minutes plus stoppage time(?: \(does not include[^)]*\))?)?[\s,]*",
    re.IGNORECASE,
)


def game_key(rules: str) -> str | None:
    """The rule's condition, ending at the game date, when the rules are about one dated game."""
    text = condition(rules)
    match = _GAME.search(text) if text else None
    if not match:
        return None
    # "the A vs B game scheduled for <date> goes to overtime": what has to happen comes last.
    tail = text[match.end():]
    tail = tail[_TIME_NOTE.match(tail).end():].strip()
    if not tail:
        return text[:match.end()]
    lead = re.sub(r"\s+(?:in|of)$", "", text[:match.start()].strip())
    return f"{lead} {tail} in {game_phrase(text)}".strip()


def _parse_date(text: str) -> date | None:
    for pattern in ("%B %d, %Y", "%b %d, %Y"):
        try:
            return datetime.strptime(text.replace(".", "").replace("Sept ", "Sep "), pattern).date()
        except ValueError:
            continue
    return None


def _resolve_pro(name: str, league: dict) -> str | None:
    """Full team name for a nickname, a city ("Milwaukee") or a city + initial ("New York G")."""
    text = normalize_text(name)
    found = {
        team for team, aliases in league.items()
        if any(re.search(rf"\b{re.escape(a)}\b", text) for a in aliases if not a.isupper())
    }
    if not found:
        found = {team for team in league if team.startswith(text + " ")}
    if not found and re.search(r" \w{1,2}$", text):
        found = {team for team in league if team.startswith(text)}
    return found.pop() if len(found) == 1 else None


@lru_cache(maxsize=50_000)
def team_words(name: str) -> frozenset[str]:
    text = re.sub(r"\ba\s*&\s*m\b", "am", name.lower())
    text = re.sub(r"(?<=\w)\s+st\b\.?(?!\s*\w)", " state", text)
    return frozenset(w for w in normalize_text(text).split() if w not in _TEAM_NOISE)


@lru_cache(maxsize=200_000)
def same_team(a: str, b: str) -> bool:
    """One name must contain the other: sharing a word is not enough ("Loyola Chicago", "Loyola Marymount")."""
    # A competition can trail the second team ("Getafe La Liga match"). Equal endings say
    # nothing about which team it is, so they are cut from both.
    names = [n.split() for n in (a, b)]
    while min(map(len, names)) > 1 and names[0][-1].lower() == names[1][-1].lower():
        shorter = [n[:-1] for n in names]
        if not all(team_words(" ".join(n)) for n in shorter):
            break  # "St. John's" and "Saint John's": the name itself is what they share
        names = shorter
    wa, wb = (team_words(" ".join(n)) for n in names)
    if wa & _QUALIFIERS != wb & _QUALIFIERS:
        return False
    region_a, region_b = (re.search(r"\(([A-Za-z]{2})\)", n) for n in (a, b))
    if region_a and region_b and region_a.group(1).lower() != region_b.group(1).lower():
        return False
    return bool((wa & wb) - _QUALIFIERS) and (wa <= wb or wb <= wa)


def _period(statement: str) -> str:
    match = _PERIOD.search(statement)
    if match:
        number = (match.group("n") or match.group("n2")).lower()
        unit = (match.group("unit") or match.group("unit2")).lower()
        unit = {"h": "half", "q": "quarter", "p": "period"}.get(unit, unit)
        return f"{_ORDINALS.get(number, number)} {unit}"
    if re.search(r"\bhalf ?time\b", statement, re.I):
        return "1 half"
    if re.search(r"\bovertime is played\b|\bgo(?:es)? to overtime\b", statement, re.I):
        return "overtime"
    # "90 minutes plus stoppage time" is how every soccer market settles, so it is not a period.
    return "regulation" if re.search(r"\bregulation\b", statement, re.I) else ""


_SUBJECT_VERB = re.compile(
    r"^(.+?) (?:wins?|scores?|covers?|records?|reach(?:es)?|leads?|is|gets?|makes?|has|beats?|combine|collectively)\b"
)


def _subject(statement: str, label: str, teams: tuple[str, str], pro_teams=None, league=None) -> int | None:
    text = re.sub(r"^(?:will )?(?:the )?", "", normalize_text(statement))

    # A pro team may be spelled two ways in one sentence: "Dallas Cowboys wins the NY Giants vs DAL Cowboys".
    verb = _SUBJECT_VERB.match(text)
    head = verb.group(1) if verb and not re.search(r"\band\b", verb.group(1)) else ""
    if pro_teams:
        for name in filter(None, (head, normalize_text(label))):
            team = _resolve_pro(name, league)
            # At most the city's abbreviation is left over; "Chase Brown Cincinnati Bengals" is a player.
            if team in pro_teams and len(set(name.split()) - set(team.split())) <= 1:
                return pro_teams.index(team)
    elif head:
        # The second team can carry the competition ("Getafe CF La Liga match").
        words = team_words(head)
        owners = [i for i in (0, 1) if words and words <= team_words(teams[i])]
        if len(owners) == 1:
            return owners[0]

    names = [normalize_text(t) for t in teams]
    # Longest first, so "Miami OH" is not read as "Miami".
    for index in sorted((0, 1), key=lambda i: -len(names[i])):
        name = names[index]
        if normalize_text(label) == name:
            return index
        if name and re.match(rf"{re.escape(name)}\b(?! and\b)", text):
            return index
    return None


def parse_game(key: str, yes_label: str = "") -> Game | None:
    match = _GAME.search(key)
    day = _parse_date(match.group("date")) if match else None
    if day is None:
        return None

    phrase = match.group("phrase")
    # "the first to score 35 points in Baltimore vs Cincinnati": only the end is a team.
    lead, _, first_team = match.group("a").rpartition(" in ")
    teams = (first_team.strip(), _AFTER_TEAM.sub("", match.group("rest")).strip())
    womens = bool(re.search(r"\bwomen'?s?\b|\bwnba\b|\(W\)", phrase, re.IGNORECASE))

    pro_teams = league = None
    if not womens and not re.search(r"\bcollege\b", phrase, re.IGNORECASE):
        for pattern, league in _LEAGUES:
            if pattern.search(phrase):
                resolved = tuple(_resolve_pro(t, league) for t in teams)
                if all(resolved) and resolved[0] != resolved[1]:
                    pro_teams = resolved
                break

    sport = next((s for s in _SPORTS if s in phrase.lower()), None)
    if sport is None and re.search(r"\bnhl\b", phrase, re.IGNORECASE):
        sport = "hockey"

    statement = f"{key[:match.start()]}{lead}".strip()
    return Game(teams, pro_teams, day, sport, womens, _period(statement), statement,
                _subject(statement, yes_label, teams, pro_teams, league))


def _team_order(a: Game, b: Game) -> tuple[int, int] | None:
    """For each team of `a`, its index in `b`; None when they are different games."""
    if a.pro_teams and b.pro_teams:
        if set(a.pro_teams) != set(b.pro_teams):
            return None
        return (0, 1) if a.pro_teams == b.pro_teams else (1, 0)
    orders = [
        order for order in ((0, 1), (1, 0))
        if all(same_team(a.teams[i], b.teams[order[i]]) for i in (0, 1))
    ]
    return orders[0] if len(orders) == 1 else None


def same_game(a: Game, b: Game) -> bool:
    if a.day != b.day or a.womens != b.womens or (a.sport and b.sport and a.sport != b.sport):
        return False
    return _team_order(a, b) is not None


@lru_cache(maxsize=200_000)
def names_in_statement(game: Game) -> frozenset[str]:
    """Capitalised words that are not team names: the player a prop is about."""
    teams = frozenset().union(*(normalize_text(t).split() for t in game.teams))
    words = re.findall(r"\b[A-Z][\w'\u2019-]+", re.sub(r"^\w+", lambda m: m.group() if m.group().lower() not in
                       {"will", "over", "under", "the", "if"} else "", game.statement))
    return frozenset(w for word in words for w in normalize_text(word).split() if len(w) >= 3 and w not in teams)


_MARGIN = re.compile(r"\bwins?\b.*\bby\b", re.IGNORECASE)
_FIRST = re.compile(r"\b(?:first|before|race)\b", re.IGNORECASE)
_HALF_AND_FULL = re.compile(r"\bhalf ?(?:time)?\b.*\band\b|\bfull game\b", re.IGNORECASE)
_UNITS = ("touchdown", "field goal", "corner", "card", "shot", "save", "rebound", "assist", "steal", "block",
          "three", "yard", "reception", "strikeout", "hit", "home run", "point", "goal", "run", "set", "game")


def _units(statement: str) -> set[str]:
    text = re.sub(r"\(.*?\)", "", statement.lower())
    found = {u for u in _UNITS if re.search(rf"\b{u}s?\b", text)}
    if "field goal" in found:
        found.discard("goal")
    if "home run" in found:
        found.discard("run")
    # "set 1" and "1st set" are periods, already compared.
    return found - {_period(statement).split(" ")[-1]}


@lru_cache(maxsize=200_000)
def _measure(statement: str) -> tuple[bool, bool, bool, frozenset[str]]:
    """(half-time AND full-time bet, winning margin, being first, units counted)."""
    return (
        bool(_HALF_AND_FULL.search(statement)),
        bool(_MARGIN.search(statement)),
        bool(_FIRST.search(_PERIOD.sub("", statement))),
        frozenset(_units(statement)),
    )


def _scores(statement: str) -> set[tuple[str, ...]]:
    """Final scores named in the statement; the order of the teams is left to the model."""
    return {tuple(sorted(s)) for s in re.findall(r"\b(\d{1,2})-(\d{1,2})\b", statement)}


def short_name(key: str) -> str:
    """A compact label: "Idaho wins (Idaho vs Utah Tech, Dec 31)"."""
    game = parse_game(key)
    if not game:
        return key
    return f"{game.statement.removesuffix(' in')} ({game.teams[0]} vs {game.teams[1]}, {game.day:%b} {game.day.day})"


def compare_games(a: Game | None, b: Game | None) -> str | None:
    """None when both markets could be the same bet on the same game, else the reject reason."""
    if a is None or b is None:
        return "one_side_not_a_game"
    if not same_game(a, b):
        return "different_game"
    if a.period != b.period:
        return "game_period_mismatch"
    both_a, margin_a, first_a, units_a = _measure(a.statement)
    both_b, margin_b, first_b, units_b = _measure(b.statement)
    if both_a or both_b:
        return "game_combined_condition"  # half-time AND full-time result: too easy to mix up
    # Winning by N is not scoring N, points are not touchdowns, and being first is not winning.
    if _scores(a.statement) != _scores(b.statement):
        return "game_measure_mismatch"
    if margin_a != margin_b or first_a != first_b or (units_a and units_b and units_a != units_b):
        return "game_measure_mismatch"
    if (a.subject is None) != (b.subject is None):
        return "game_side_mismatch"
    if a.subject is not None:
        return None if _team_order(a, b)[a.subject] == b.subject else "game_side_mismatch"
    players_a, players_b = names_in_statement(a), names_in_statement(b)
    if bool(players_a) != bool(players_b) or (players_a and not players_a & players_b):
        return "game_player_mismatch"
    return None


# ----------------------------------------------------------------------
# Standard bets whose every fact can be read, so no model has to judge them
# ----------------------------------------------------------------------
_IN_PERIOD = r"(?: in the (?P<period>[\w ]+?))?"
_AMOUNT = r"(?:over|more than) (?P<n>\d+\.5) (?:total )?(?P<unit>point|goal)s"
_STANDARD_BETS = (
    ("winner", re.compile(r"^(?P<who>.+?) wins(?: the (?P<period>[\w ]+))?$", re.IGNORECASE)),
    ("margin", re.compile(rf"^(?P<who>.+?) wins(?: the (?P<period2>[\w ]+?))? by {_AMOUNT}{_IN_PERIOD}$", re.IGNORECASE)),
    ("team total", re.compile(rf"^(?P<who>.+?) scores {_AMOUNT}{_IN_PERIOD}$", re.IGNORECASE)),
    ("game total", re.compile(rf"^{_AMOUNT} are scored{_IN_PERIOD}$", re.IGNORECASE)),
    ("game total", re.compile(
        rf"^(?:the teams|.+? and .+?) (?:collectively score|combine for) {_AMOUNT}{_IN_PERIOD}$", re.IGNORECASE)),
)
# Overtime may or may not count toward the last period, so those go to the model.
_RULED_PERIODS = {"", "1 half", "1 quarter", "2 quarter", "3 quarter", "1 period", "2 period"}
_RULED_SPORTS = {"basketball", "football", "hockey"}


def standard_bet(game: Game) -> tuple | None:
    """(kind, number, unit) for a plain winner, margin, team total or game total, else None."""
    if game.period not in _RULED_PERIODS or game.sport not in _RULED_SPORTS:
        return None
    statement = re.sub(r"\s+(?:in|of)$", "", game.statement)
    for kind, pattern in _STANDARD_BETS:
        match = pattern.match(statement)
        if not match:
            continue
        found = match.groupdict()
        # The only words allowed beyond the bet itself are a team and a period that was understood.
        if bool(found.get("period") or found.get("period2")) != bool(game.period):
            return None
        if (kind == "game total") != (game.subject is None):
            return None
        if kind == "game total" and names_in_statement(game):
            return None  # two players, not the two teams
        return kind, found.get("n"), (found.get("unit") or "").lower()
    return None


def same_standard_bet(a: Game | None, b: Game | None) -> str | None:
    """Why two games markets are certainly the same bet, or None when a model has to look."""
    if a is None or b is None or compare_games(a, b) is not None:
        return None
    bet = standard_bet(a)
    if bet is None or bet != standard_bet(b) or a.sport != b.sport:
        return None
    if not (a.pro_teams and b.pro_teams):
        # Outside the pro leagues there is no team table, so the names must be the same words.
        order = _team_order(a, b)
        if any(team_words(a.teams[i]) != team_words(b.teams[order[i]]) for i in (0, 1)):
            return None
    kind, number, unit = bet
    detail = f" over {number} {unit}s" if number else ""
    return f"Same game, side and {kind}{detail}{f' ({a.period})' if a.period else ''}, read from both rules."
