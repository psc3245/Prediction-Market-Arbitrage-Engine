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
        search_start = 0

        while True:
            pos = window.find(qualifier, search_start)

            if pos == -1:
                break

            # Don't consider a qualifier that occurs inside the date itself
            if pos < date_start:
                distance = date_start - pos
            elif pos >= date_end:
                distance = pos - date_end
            else:
                search_start = pos + 1
                continue

            matches.append((distance, qualifier))
            search_start = pos + 1

    if not matches:
        return None

    # Smallest distance = closest qualifier to the date
    return min(matches, key=lambda x: x[0])[1]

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

            # Day
            if d.group(1):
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

    # ---------------------------------------------------------
    # Month without day -> first day of month
    # ---------------------------------------------------------
    if day is None and month is not None:
        day = "01"

    # ---------------------------------------------------------
    # Month without year -> current year
    # ---------------------------------------------------------
    if month is not None and year is None:
        year = str(date.today().year)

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
    
def collect_all_teams(question):
    text = normalize_text(question)

    leagues = [
        ("NFL", constants.NFL_TEAMS),
        ("NBA", constants.NBA_TEAMS),
        ("MLB", constants.MLB_TEAMS),
        ("NHL", constants.NHL_TEAMS),
    ]

    matches = []

    is_all_caps = question == question.upper()

    for league_name, league in leagues:
        for team, aliases in league.items():
            matched = False

            for alias in aliases:

                # Abbreviation (KC, BUF, LAL, etc.)
                if alias.isupper():
                    if is_all_caps:
                        continue

                    if re.search(rf"\b{re.escape(alias)}\b", question):
                        matched = True
                        break

                # Team name / nickname (Chiefs, Bills, etc.)
                else:
                    if re.search(rf"\b{re.escape(alias)}\b", text):
                        matched = True
                        break

            if matched:
                matches.append((league_name, team))

    return matches
    
def normalize_teams_names(teams: tuple[str, str]) -> tuple[str, str]:
    return tuple(sorted([t.lower() for t in teams]))

def extract_numeric_thresholds(question: str) -> list[str]:
    normalized = normalize_text(question)

    thresholds = []

    # Money / abbreviated large numbers: $100k, $150k
    thresholds.extend(
        re.findall(
            r"\$?\d+(?:\.\d+)?[kmb]\+?",
            normalized
        )
    )

    # Explicit count thresholds: 9+, 5+
    thresholds.extend(
        re.findall(
            r"\b\d+(?:\.\d+)?\+",
            normalized
        )
    )

    # Basis points: 25 bps, 50 bps
    thresholds.extend(
        re.findall(
            r"\b\d+(?:\.\d+)?\s*bps\b",
            normalized
        )
    )

    # Numeric spreads
    thresholds.extend(
        re.findall(
            r"\bspread\s+(?:of\s+)?(\d+(?:\.\d+)?)",
            normalized
        )
    )

    return thresholds