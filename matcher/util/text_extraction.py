import re
from datetime import date
import util.constants as constants
from collections import defaultdict

def normalize_text(text: str) -> str:
    """Normalize text for comparison."""
    text = text.lower()
    text = re.sub(r'[^\w\s]', ' ', text)
    text = re.sub(r"\s+", " ", text)
    return text.strip()

# Longest gap, in characters, between "by" and the date it qualifies
# ("by the end of December" is 14).
MAX_BY_DISTANCE = 16
_BY_GAP = re.compile(r"(?:\s+(?:the|end|of|day|date|close|closing))*\s+")


def _get_nearest_qualifier(text: str, start: int, end: int) -> str | None:
    """
    Find the nearest deadline qualifier ('before', 'after', or 'by')
    within a window around the matched date span.
    """

    window_size = 50

    window_start = max(0, start - window_size)
    window_end = min(len(text), end + window_size)

    window = text[window_start:window_end]

    # Position of the date within the window
    date_start = start - window_start
    date_end = end - window_start

    matches = []

    for qualifier in ("before", "after", "by"):
        # Whole words only: "by" must not match inside "Libya", "baby", "maybe".
        for found in re.finditer(rf"\b{qualifier}\b", window):
            pos = found.start()

            # Don't consider a qualifier that occurs inside the date itself
            if pos < date_start:
                distance = date_start - pos
            elif pos >= date_end:
                distance = pos - date_end
            else:
                continue

            # "by" is also the word for amounts ("cut rates by 25 bps in September",
            # "win by more than 6.5 points"). It only qualifies a date when it sits
            # right in front of it ("by August 31", "by the end of December").
            if qualifier == "by":
                if pos >= date_start or distance > MAX_BY_DISTANCE:
                    continue
                # Only filler words may sit between "by" and the date: "by 25 bps in
                # September" has an amount and "in" in between, so it is not a deadline.
                if not _BY_GAP.fullmatch(window[found.end():date_start]):
                    continue

            matches.append((distance, qualifier, pos < date_start))

    if not matches:
        return None

    # A qualifier qualifies the date that FOLLOWS it ("by Nov 30"). One after the date
    # usually belongs to the next date phrase ("by Nov 30 - Before December 2026"),
    # so qualifiers in front of the date win and the closest one among them is used.
    in_front = [m for m in matches if m[2]]
    candidates = in_front or matches

    return min(candidates, key=lambda m: m[0])[1]

def get_deadline(question: str) -> tuple | None:

    text_lower = normalize_text(question)
    tokens = text_lower.split()

    raw_tokens = []

    before_or_after = None
    month = None
    day = None
    year = None

    # ---------------------------------------------------------
    # Find the first month mentioned in the actual sentence
    # ---------------------------------------------------------
    found_month = None
    first_pos = len(text_lower)

    for month_name in sorted(
        constants.MONTHS.keys(),
        key=len,
        reverse=True
    ):
        match = re.search(rf"\b{month_name}\b", text_lower)

        if match and match.start() < first_pos:
            first_pos = match.start()
            found_month = month_name

    # ---------------------------------------------------------
    # Month + optional day + optional year
    # Example:
    #   November
    #   November 15
    #   November 15, 2026
    #   November 2026
    # ---------------------------------------------------------
    if found_month:

        month = constants.MONTHS[found_month]
        raw_tokens.append(found_month)

        pattern = (
            rf'\b{found_month}\.?,?\s*'
            rf'(\d{{1,2}})?'
            rf'(?:st|nd|rd|th)?'
            rf'(?:,?\s*(\d{{4}}))?\b'
        )

        d = re.search(pattern, text_lower)

        if d:

            # Day. normalize_text() strips "$" and arrows, so a price right after
            # the month ("in October? - $85") would look like "October 85". The
            # digits only count as a day when they follow the month in the
            # original text and are a real day number.
            if d.group(1):
                attached_to_month = re.search(
                    rf"\b{re.escape(found_month)}\b\.?,?\s*{d.group(1)}(?:st|nd|rd|th)?\b",
                    question.lower(),
                )
                if attached_to_month and 1 <= int(d.group(1)) <= 31:
                    day = d.group(1).zfill(2)
                    raw_tokens.append(d.group(1))

            # Year
            if d.group(2):
                year = d.group(2)
                raw_tokens.append(d.group(2))

            # -------------------------------------------------
            # Determine qualifier based on proximity to THIS
            # specific date match.
            # -------------------------------------------------
            before_or_after = _get_nearest_qualifier(
                text_lower,
                d.start(),
                d.end()
            )

    # ---------------------------------------------------------
    # Handle "Monday of November", "Friday of December", etc.
    # ---------------------------------------------------------
    if day is None:

        day_regex = "|".join(
            sorted(
                [
                    d.replace("-", "[- ]")
                    for d in constants.DAYS.keys()
                ],
                key=len,
                reverse=True
            )
        )

        for month_name in sorted(
            constants.MONTHS.keys(),
            key=len,
            reverse=True
        ):

            pattern = rf'\b({day_regex})\s+of\s+{month_name}\b'

            m = re.search(pattern, text_lower)

            if m:

                month = constants.MONTHS[month_name]
                raw_tokens.append(month_name)

                day = constants.DAYS[m.group(1)]
                raw_tokens.append(m.group(1))

                # Determine qualifier nearest to this date expression
                before_or_after = _get_nearest_qualifier(
                    text_lower,
                    m.start(),
                    m.end()
                )

                break

    # ---------------------------------------------------------
    # Handle standalone day names
    # Example: "by Friday"
    # ---------------------------------------------------------
    if day is None:

        for d in sorted(
            constants.DAYS.keys(),
            key=len,
            reverse=True
        ):

            if d in tokens:

                day = constants.DAYS[d]
                raw_tokens.append(d)

                # Find the actual occurrence in the text so we can
                # determine the nearest qualifier.
                match = re.search(
                    rf'\b{re.escape(d)}\b',
                    text_lower
                )

                if match:
                    before_or_after = _get_nearest_qualifier(
                        text_lower,
                        match.start(),
                        match.end()
                    )

                break

    # ---------------------------------------------------------
    # Special cases
    # ---------------------------------------------------------
    if "this month" in text_lower:

        today = date.today()

        wrapped_year = today.year + (
            1 if today.month == 12 else 0
        )

        month = str(today.month % 12 + 1).zfill(2)
        year = str(wrapped_year)

        raw_tokens.append("this month")

    if "this year" in text_lower:

        year = str(date.today().year)
        raw_tokens.append("this year")

    # ---------------------------------------------------------
    # Explicit year
    # ---------------------------------------------------------
    for token in tokens:

        if token in constants.YEARS:

            year = token
            raw_tokens.append(token)

            break

    # ---------------------------------------------------------
    # No date information
    # ---------------------------------------------------------
    if year is None and month is None and day is None:
        return None

    # A day written in the text, as opposed to the "first of the month" default below.
    explicit_day = day is not None

    # ---------------------------------------------------------
    # Month without day -> first day of month
    # ---------------------------------------------------------
    if day is None and month is not None:
        day = "01"

    # ---------------------------------------------------------
    # Month without year -> the next time that month comes round
    # ---------------------------------------------------------
    if month is not None and year is None:
        today = date.today()
        year = str(today.year + (int(month) < today.month))

    # ---------------------------------------------------------
    # Year only -> December 31
    # ---------------------------------------------------------
    if month is None and day is None and year is not None:

        before_or_after = "by"
        month = "12"
        day = "31"

    # ---------------------------------------------------------
    # Normalize one-digit days
    # ---------------------------------------------------------
    if day is not None and len(str(day)) == 1:
        day = "0" + str(day)

    # ---------------------------------------------------------
    # Day without month/year isn't enough
    # ---------------------------------------------------------
    if day is not None and month is None and year is None:
        return None

    # ---------------------------------------------------------
    # Day + year but no month -> assume current month
    # ---------------------------------------------------------
    if day is not None and month is None and year is not None:
        month = str(date.today().month).zfill(2)

    # A date that does not exist ("February 30") is no usable deadline.
    try:
        date(int(year), int(month), int(day))
    except (TypeError, ValueError):
        return None

    # "...on Dec 31" names that day, so it is included, like "by Dec 31". Without
    # this the bare date would read as "before Dec 31" and end a day early.
    if before_or_after is None and explicit_day:
        before_or_after = "by"

    return (
        before_or_after,
        f"{month}-{day}-{year}",
        raw_tokens
    )

def get_candidates(question, NLP):
    SENTENCE_OPENERS = ["will", "what", "who", "how", "does", ]
    
    tokens = question.split()
    if not tokens:
        return []
    if tokens[0].lower() in SENTENCE_OPENERS:
        tokens = tokens[1:]
        
    stripped = ' '.join(tokens)
    
    doc = NLP(stripped)
    
    ents = []
    
    for e in doc.ents:
        if e.label_ in constants.UNWANTED_ENT_LABELS:
            continue
        candidate = e.text.strip()
        if len(normalize_text(candidate).strip()) < constants.MIN_ENTITY_LENGTH:
            continue
        ents.append(candidate)

    
    return ents

def get_whats_left(question, deadline, candidates):
    
    tokens = normalize_text(question).split()

    filtered = []

    entity_words = set()
    for entity in candidates:
        entity_words.update(normalize_text(entity).split())

    deadline_words = set()
    if deadline is not None:
        _, _, raw_tokens = deadline
        for token in raw_tokens:
            if isinstance(token, re.Match):
                deadline_words.update(normalize_text(token.group(0)).split())
            else:
                deadline_words.update(normalize_text(str(token)).split())

    for token in tokens:
        if token in constants.DAYS:
            continue
        elif token in {"before", "after", "by"}:
            continue
        elif token in constants.YEARS:
            continue
        elif token in constants.MONTHS:
            continue
        elif token in entity_words:
            continue
        elif token in deadline_words:
            continue
        elif token in constants.NOISE_WORDS:
            continue

        filtered.append(token)

    return filtered

def check_professional_matchup(question):
    matches = collect_all_teams(question)
    leagues = defaultdict(list)
    for match in matches:
        leagues[match[0]].append(match[1])
        if len(leagues[match[0]]) > 2:
            # Too Messy
            return None
    pairs = [teams for league, teams in leagues.items() if len(teams) == 2]
    if len(pairs) == 1:
        return tuple(sorted(pairs[0]))
    return None
    
_LEAGUES = (
    ("NFL", constants.NFL_TEAMS),
    ("NBA", constants.NBA_TEAMS),
    ("MLB", constants.MLB_TEAMS),
    ("NHL", constants.NHL_TEAMS),
)


def _compile_team_patterns():
    # (league, team, [(is_abbreviation, pattern), ...])
    compiled = []
    for league_name, league in _LEAGUES:
        for team, aliases in league.items():
            patterns = [
                (alias.isupper(), re.compile(rf"\b{re.escape(alias)}\b"))
                for alias in aliases
            ]
            compiled.append((league_name, team, patterns))
    return compiled


_TEAM_PATTERNS = _compile_team_patterns()


def collect_all_teams(question):
    text = normalize_text(question)

    # Abbreviations (KC, BUF, ...) only count in the original casing, and never
    # in an all-caps title where every word looks like an abbreviation.
    is_all_caps = question == question.upper()

    matches = []

    for league_name, team, patterns in _TEAM_PATTERNS:
        for is_abbreviation, pattern in patterns:
            if is_abbreviation:
                if not is_all_caps and pattern.search(question):
                    matches.append((league_name, team))
                    break
            elif pattern.search(text):
                matches.append((league_name, team))
                break

    return matches

def normalize_teams_names(teams: tuple[str, str]) -> tuple[str, str]:
    return tuple(sorted([t.lower() for t in teams]))

def extract_numeric_thresholds(question: str) -> list[tuple[float, str | None]]:
    """
    Extract numeric threshold conditions from a prediction-market question.

    Returns canonical (value, direction) tuples.

    Examples:
        "$150k"             -> (150000.0, None)
        "$150,000"          -> (150000.0, None)
        "150000"            -> (150000.0, None)

        "9+"                -> (9.0, "ge")
        "at least 9"        -> (9.0, "ge")
        "9 or more"         -> (9.0, "ge")

        "more than 9"       -> (9.0, "gt")
        "above $100k"       -> (100000.0, "gt")

        "below $100k"       -> (100000.0, "lt")
        "less than 100"     -> (100.0, "lt")
        "at most 100"       -> (100.0, "le")

        "25 bps"            -> (25.0, None)
        "25 basis points"   -> (25.0, None)
        "5%"                -> (5.0, None)
        "5 percent"         -> (5.0, None)

    The extractor intentionally works from the raw question rather than
    normalize_text(), because normalize_text() removes "$", ".", "," and "+".
    """

    text = question.lower()

    # The patterns below read digits only, so the sign of "-0.1%" is taken off here and put
    # back at the end. It must touch the number and follow a space, so that ranges ("1-25"),
    # scores ("2-1") and separators (" - ") do not count.
    signed = r"(?<!\S)-(?=(\$?\d[\d,]*(?:\.\d+)?[kmb]?))"
    negative_numbers = [m.group(1) for m in re.finditer(signed, text)]
    text = re.sub(signed, "", text)

    thresholds: list[tuple[float, str | None]] = []

    # ---------------------------------------------------------
    # Helpers
    # ---------------------------------------------------------

    def parse_number(raw: str) -> float:
        """
        Convert:
            150
            150,000
            150.5
            $150k
            1.5m
        into a float.
        """
        value = raw.replace("$", "").replace(",", "").strip()

        multiplier = 1.0

        if value[-1:] == "k":
            multiplier = 1_000.0
            value = value[:-1]
        elif value[-1:] == "m":
            multiplier = 1_000_000.0
            value = value[:-1]
        elif value[-1:] == "b":
            multiplier = 1_000_000_000.0
            value = value[:-1]

        return float(value) * multiplier

    def add(raw: str, direction: str | None = None):
        thresholds.append((parse_number(raw), direction))

    # Number pattern:
    #   150
    #   150.5
    #   150,000
    #   150,000.50
    #   $150k
    #   $150.5m
    number = r"\$?\d[\d,]*(?:\.\d+)?[kmb]?"

    # ---------------------------------------------------------
    # Explicit directional phrases
    # ---------------------------------------------------------
    
    # Symbols and further phrasings, each (regex before the number, direction)
    prefixed = [
        (r"(?:\u2265|>=)\s*", "ge"),
        (r"(?:\u2264|<=)\s*", "le"),
        (r">\s*", "gt"),
        (r"<\s*", "lt"),
        (r"\bgreater\s+than\s+", "gt"),
        (r"(?<!\bno\s)\b(?:fewer|lower|smaller)\s+than\s+", "lt"),
        (r"\bno\s+more\s+than\s+", "le"),
        (r"\bno\s+(?:less|fewer)\s+than\s+", "ge"),
        (r"\bat\s+or\s+above\s+", "ge"),
        (r"\bat\s+or\s+below\s+", "le"),
        (r"\bup\s+to\s+", "le"),
        (r"\bexceed(?:s|ing)?\s+", "gt"),
    ]
    for prefix, direction in prefixed:
        for match in re.finditer(rf"{prefix}(?P<num>{number})\b", text):
            add(match.group("num"), direction)

    suffixed = [
        (r"\s*%?\s+(?:or|and)\s+(?:higher|above|more|greater)\b", "ge"),
        (r"\s*%?\s+(?:or|and)\s+(?:lower|below|fewer|less)\b", "le"),
    ]
    for suffix, direction in suffixed:
        for match in re.finditer(rf"(?P<num>{number}){suffix}", text):
            add(match.group("num"), direction)

    # ---------------------------------------------------------
    # N+ syntax
    # ---------------------------------------------------------

    for match in re.finditer(
        r"\b(?P<num>\d[\d,]*(?:\.\d+)?)\+",
        text,
    ):
        add(match.group("num"), "ge")

    # at least N
    for match in re.finditer(
        rf"\bat\s+least\s+(?P<num>{number})\b",
        text,
    ):
        add(match.group("num"), "ge")

    # N or more
    for match in re.finditer(
        rf"\b(?P<num>{number})\s+or\s+more\b",
        text,
    ):
        add(match.group("num"), "ge")

    # more than N
    for match in re.finditer(
        rf"(?<!\bno\s)\bmore\s+than\s+(?P<num>{number})\b",
        text,
    ):
        add(match.group("num"), "gt")

    # at most N
    for match in re.finditer(
        rf"\bat\s+most\s+(?P<num>{number})\b",
        text,
    ):
        add(match.group("num"), "le")

    # N or less
    for match in re.finditer(
        rf"\b(?P<num>{number})\s+or\s+less\b",
        text,
    ):
        add(match.group("num"), "le")

    # less than N
    for match in re.finditer(
        rf"(?<!\bno\s)\bless\s+than\s+(?P<num>{number})\b",
        text,
    ):
        add(match.group("num"), "lt")

    # above N
    for match in re.finditer(
        rf"\babove\s+(?P<num>{number})\b",
        text,
    ):
        add(match.group("num"), "gt")

    # below N
    for match in re.finditer(
        rf"\bbelow\s+(?P<num>{number})\b",
        text,
    ):
        add(match.group("num"), "lt")

    # over N
    for match in re.finditer(
        rf"\bover\s+(?P<num>{number})\b",
        text,
    ):
        add(match.group("num"), "gt")

    # under N
    for match in re.finditer(
        rf"\bunder\s+(?P<num>{number})\b",
        text,
    ):
        add(match.group("num"), "lt")

    

    # ---------------------------------------------------------
    # Money / abbreviated numbers
    #
    # Examples:
    #   $100k
    #   $150k
    #   $150,000
    #   150000
    #
    # These have no explicit direction here.
    # ---------------------------------------------------------

    money_or_abbreviated = rf"(?P<num>\$?\d[\d,]*(?:\.\d+)?[kmb])\b"

    for match in re.finditer(money_or_abbreviated, text):
        add(match.group("num"))

    # Explicit dollar amounts, including comma-separated values.
    dollar_amount = rf"(?P<num>\$\d[\d,]*(?:\.\d+)?)\b"

    for match in re.finditer(dollar_amount, text):
        add(match.group("num"))

    # ---------------------------------------------------------
    # Basis points
    # ---------------------------------------------------------

    bps = rf"(?P<num>{number})\s*(?:bps|basis\s+points)\b"

    for match in re.finditer(bps, text):
        add(match.group("num"))

    # ---------------------------------------------------------
    # Percent
    # ---------------------------------------------------------

    percent = rf"(?P<num>{number})\s*(?:%|percent|percentage)"

    for match in re.finditer(percent, text):
        add(match.group("num"))

    # ---------------------------------------------------------
    # Numeric spreads
    #
    # Handles:
    #   spread 3.5
    #   spread of 3.5
    #   spread 6.5
    # ---------------------------------------------------------

    spread = rf"\bspread\s+(?:of\s+)?(?P<num>{number})\b"

    for match in re.finditer(spread, text):
        add(match.group("num"))

    # ---------------------------------------------------------
    # Plain decimal numbers
    #
    # This intentionally only catches decimals, rather than every
    # bare integer. That avoids interpreting years such as 2026
    # and arbitrary numbers in dates as thresholds.
    #
    # Examples:
    #   3.5
    #   6.5
    # ---------------------------------------------------------

    decimal = r"(?<![\w.,])(?P<num>\d{1,3}(?:,\d{3})+\.\d+|\d+\.\d+)\b"

    for match in re.finditer(decimal, text):
        add(match.group("num"))

    # ---------------------------------------------------------
    # Bare threshold numbers in explicit contextual phrases
    #
    # Handles:
    #   score 9
    #   reach 9
    #   hit 150000
    #   get 9
    #
    # This is deliberately contextual instead of extracting every
    # integer from the question.
    # ---------------------------------------------------------

    contextual_integer = rf"""
        \b
        (?:score|scores|scored|reach|reaches|reached|hit|hits|hitting|
           get|get to|gets|get over|have|has|total|totals)
        \s+
        (?P<num>{number})
        (?!\+)
        \b
    """

    for match in re.finditer(contextual_integer, text, re.VERBOSE):
        add(match.group("num"))

    # "win 246", "hold 52": a bare number after these verbs is a count, but
    # "win 2026 World Cup" is a year, so year-like values are skipped.
    for match in re.finditer(rf"\b(?:hold|holds|win|wins|won)\s+(?P<num>{number})\b", text):
        if 1900 <= parse_number(match.group("num")) <= 2100:
            continue
        add(match.group("num"))

    # ---------------------------------------------------------
    # "exactly N" and "N <count noun>": "exactly 56 seats", "52 senate seats"
    # ---------------------------------------------------------

    for match in re.finditer(rf"\bexactly\s+(?P<num>{number})\b", text):
        add(match.group("num"), "eq")

    count_noun = (
        r"(?:seats?|games?|goals?|points?|votes?|states|countries|medals?|"
        r"touchdowns?|home\s+runs?|rebounds?|assists?|wins)"
    )

    for match in re.finditer(
        rf"(?<![\w.$-])(?P<num>\d{{1,6}}(?:\.\d+)?)(?:\s+[a-z]+)?\s+{count_noun}\b",
        text,
    ):
        if 1900 <= float(match.group("num")) <= 2100:
            continue
        add(match.group("num"))

    # ---------------------------------------------------------
    # Ranges: "246-249 seats", "3 to 5 goals", "$88,000 to 88,499.99",
    # "between 190 and 194 seats"
    #
    # Stored as a lower bound (ge) and an upper bound (le). Bare years
    # ("2025-26") and district codes ("PA-17") are not ranges.
    # ---------------------------------------------------------

    range_number = r"\$?\d[\d,]*(?:\.\d+)?[kmb]?"

    def add_range(raw_low: str, raw_high: str):
        # A bare 4-digit 19xx/20xx bound is a year, not an amount.
        for raw in (raw_low, raw_high):
            if re.fullmatch(r"(?:19|20)\d\d", raw):
                return

        low, high = parse_number(raw_low), parse_number(raw_high)

        if low < high:
            thresholds.append((low, "ge"))
            thresholds.append((high, "le"))
        else:
            thresholds.append((low, None))
            thresholds.append((high, None))

    between_pattern = (
        rf"\bbetween\s+(?P<low>{range_number})\s+and\s+(?P<high>{range_number})(?![\w-])"
    )
    for match in re.finditer(between_pattern, text):
        add_range(match.group("low"), match.group("high"))

    range_pattern = (
        rf"(?<![\w.,$-])(?P<low>{range_number})\s*(?:-|\u2013|\u2014|\bto\b)\s*"
        rf"(?P<high>{range_number})(?![\w-])"
    )
    for match in re.finditer(range_pattern, text):
        add_range(match.group("low"), match.group("high"))

    # ---------------------------------------------------------
    # Remove duplicates.
    # ---------------------------------------------------------

    negatives = {parse_number(raw) for raw in negative_numbers}
    return list({(-value if value in negatives else value, direction) for value, direction in thresholds})


def _compile_keyword_patterns():
    patterns = []
    for group in constants.KEYWORD_GROUPS:
        keywords = sorted(
            {normalize_text(k) for k in group if normalize_text(k)},
            key=len,
            reverse=True,
        )
        patterns.append(
            re.compile(r"\b(?:" + "|".join(re.escape(k) for k in keywords) + r")\b")
        )
    return patterns


_KEYWORD_PATTERNS = _compile_keyword_patterns()


def get_keyword_group_ids(question: str) -> set[int]:
    text = normalize_text(question)
    return {i for i, pattern in enumerate(_KEYWORD_PATTERNS) if pattern.search(text)}


_NEGATION_PATTERNS = [
    re.compile(rf"\b{re.escape(word)}\b") for word in constants.NEGATION_WORDS
]


def negation_parity(question: str) -> int:
    """1 if the question contains an odd number of negation words, else 0."""
    text = normalize_text(question)
    return sum(bool(p.search(text)) for p in _NEGATION_PATTERNS) % 2


def compare_numeric_thresholds(t1, t2) -> str | None:
    """
    Compare two extract_numeric_thresholds() results.

    Returns None when they are compatible, otherwise the reject reason:
      numeric_one_side_only     only one question states a threshold
      numeric_threshold_mismatch  no shared value, or a shared value with
                                  conflicting directions (above vs below,
                                  "9+" vs "more than 9")
    """
    if not t1 and not t2:
        return None

    if not t1 or not t2:
        return "numeric_one_side_only"

    values1 = {v for v, _ in t1}
    values2 = {v for v, _ in t2}
    shared = values1 & values2

    if not shared:
        return "numeric_threshold_mismatch"

    for value in shared:
        dirs1 = {d for v, d in t1 if v == value}
        dirs2 = {d for v, d in t2 if v == value}
        for d1 in dirs1:
            for d2 in dirs2:
                if d1 is not None and d2 is not None and d1 != d2:
                    return "numeric_threshold_mismatch"

    return None


# Words that come from weak keyword phrases ("world cup", "ballon d'or",
# "election", ...) or are bare years describe the KIND of event, not who/what it
# is about, so they must not count as a shared entity.
GENERIC_ENTITY_WORDS = frozenset(
    {
        word
        for group_id in constants.WEAK_KEYWORD_GROUP_IDS
        for keyword in constants.KEYWORD_GROUPS[group_id]
        for word in normalize_text(keyword).split()
    }
    | set(constants.YEARS)
    | set(constants.NOISE_WORDS)
)


def entity_words(entities: list[str]) -> frozenset[str]:
    """Distinctive words from extracted entities (generic event words removed)."""
    return frozenset(
        word
        for entity in entities
        for word in normalize_text(entity).split()
        if len(word) >= 2 and word not in GENERIC_ENTITY_WORDS
    )


def is_generic_entity(entity: str) -> bool:
    """True when an entity has no distinctive word ("the 2026 World Cup")."""
    return not entity_words([entity])


_PROPER_NOUN = re.compile(r"[A-Z][\w'\u2019-]*")

_QUESTION_WORDS = frozenset({
    "will", "what", "who", "how", "does", "did", "is", "are", "can", "could",
    "would", "should", "which", "when", "where", "why", "has", "have", "do",
})


def proper_noun_words(question: str) -> frozenset[str]:
    """Capitalized words from the raw question.

    A fallback for names spaCy misses ("Will Haaland claim the Silver Ball?"
    yields no entities at all). Skipped for all-caps titles, where every word
    looks capitalized.
    """
    if question == question.upper():
        return frozenset()

    words = set()
    for token in _PROPER_NOUN.findall(question):
        for word in normalize_text(token).split():
            if (
                len(word) >= 3
                and word not in GENERIC_ENTITY_WORDS
                and word not in _QUESTION_WORDS
                and word not in constants.MONTHS
                and word not in constants.DAYS
            ):
                words.add(word)
    return frozenset(words)
