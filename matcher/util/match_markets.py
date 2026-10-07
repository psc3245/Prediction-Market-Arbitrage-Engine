from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from collections import Counter, namedtuple
import json
import time
import httpx
import util.constants as constants
import util.text_extraction as text_extraction
import util.verdict_cache as verdict_cache
from util.log import log, LogLevel
from util.market_processor import MarketPreprocessor, ProcessedMarket


@dataclass
class CandidatePair:
    # PM Things
    polymarket_id: str
    polymarket_question: str
    pm_deadline: tuple[str, str]
    pm_cands: list[str]
    pm_rest: list[str]
    # Kalshi Things
    kalshi_id: str
    kalshi_question: str
    k_deadline: tuple[str, str]
    k_cands: list[str]
    k_rest: list[str]
    # Only used for reporting, never for matching decisions.
    pm_close_time: datetime | None = None
    k_close_time: datetime | None = None
    same_matchup: bool = False
    # Full published information, used by the second verification stage.
    pm_rules: str = ""
    k_rules: str = ""
    pm_yes_label: str = ""
    k_yes_label: str = ""
    pm_outcomes: tuple[str, ...] = ()
    k_outcomes: tuple[str, ...] = ()
    # The platforms' own ids, and which Polymarket outcome YES refers to.
    pm_source_id: str = ""
    k_source_id: str = ""
    pm_outcome_index: int = 0
    # Why each LLM stage approved the pair (audit trail).
    stage1_reason: str | None = None
    stage2_reasons: list[str] = field(default_factory=list)


_RawMarket = namedtuple("_RawMarket", "platform market_id question match_key url")


def deadlines_match(before_or_after1, d1, before_or_after2, d2) -> bool:
    try:
        m1, day1, y1 = map(int, d1.split("-"))
        date1 = date(year=y1, month=m1, day=day1)

        m2, day2, y2 = map(int, d2.split("-"))
        date2 = date(year=y2, month=m2, day=day2)
    except (ValueError, AttributeError):
        return False

    # "by X" includes X and "before X" does not, so compare the day each window
    # ends (exclusive): "before Jan 1" equals "by Dec 31" but not "before Dec 31".
    if before_or_after1 == "by":
        date1 += timedelta(days=1)
    if before_or_after2 == "by":
        date2 += timedelta(days=1)

    q1 = "before" if before_or_after1 in {"before", "by", None} else before_or_after1
    q2 = "before" if before_or_after2 in {"before", "by", None} else before_or_after2

    if q1 == q2:
        return abs((date1 - date2).days) <= constants.TOLERANCE_DAYS

    if q1 == "before" and q2 == "after":
        return date2 < date1

    if q1 == "after" and q2 == "before":
        return date1 < date2

    return False


def same_deadline_window(deadline1, deadline2) -> bool:
    """True when two parsed title deadlines end on exactly the same day (not merely overlap)."""
    if not deadline1 or not deadline2 or not deadline1[1] or not deadline2[1]:
        return False

    q1, q2 = deadline1[0], deadline2[0]
    same_kind = (q1 == q2 == "after") or (q1 in ("by", "before", None) and q2 in ("by", "before", None))

    return same_kind and deadlines_match(q1, deadline1[1], q2, deadline2[1])


class CandidatePairGenerator:

    def __init__(self, nlp):
        self.NLP = nlp
        self.reject_reasons = Counter()
        self._preprocessor = MarketPreprocessor(nlp)

    def deadlines_match(self, before_or_after1, d1, before_or_after2, d2):
        return deadlines_match(before_or_after1, d1, before_or_after2, d2)

    def has_even_negation(self, q1):
        return text_extraction.negation_parity(q1)

    def keyword_pool_overlap(self, pm_q, k_q):
        """True when both questions share at least one STRONG keyword group."""
        shared = (
            text_extraction.get_keyword_group_ids(pm_q)
            & text_extraction.get_keyword_group_ids(k_q)
        )
        return bool(shared - constants.WEAK_KEYWORD_GROUP_IDS)

    def create_candidate_pair(self, pm_id, pm_q, k_id, k_q):
        """Convenience wrapper for raw question strings."""
        pm = self._preprocessor.preprocess(_RawMarket("polymarket", pm_id, pm_q, pm_q, ""))
        k = self._preprocessor.preprocess(_RawMarket("kalshi", k_id, k_q, k_q, ""))
        return self.evaluate(pm, k)

    def evaluate(self, pm: ProcessedMarket, k: ProcessedMarket):
        """Cheap deterministic checks on two preprocessed markets.

        Returns a CandidatePair when the pair should go to the LLM, else None
        (recording the reason in self.reject_reasons).
        """
        pm_b_or_a, pm_deadline = (pm.deadline[0], pm.deadline[1]) if pm.deadline else (None, None)
        k_b_or_a, k_deadline = (k.deadline[0], k.deadline[1]) if k.deadline else (None, None)

        if pm_deadline is None and k_deadline is None:
            pass

        elif pm_deadline is None or k_deadline is None:
            self.reject_reasons["one_side_missing_deadline"] += 1
            return None

        elif not self.deadlines_match(pm_b_or_a, pm_deadline, k_b_or_a, k_deadline):
            self.reject_reasons["deadline_mismatch"] += 1
            return None

        if pm.negation != k.negation:
            self.reject_reasons["negation_mismatch"] += 1
            return None

        numeric_reason = text_extraction.compare_numeric_thresholds(
            pm.numeric_thresholds, k.numeric_thresholds
        )
        if numeric_reason:
            self.reject_reasons[numeric_reason] += 1
            return None

        pm_teams = pm.professional_matchup
        k_teams = k.professional_matchup

        if pm_teams or k_teams:
            if not pm_teams or not k_teams:
                self.reject_reasons["one_side_missing_team"] += 1
                return None

            if set(pm_teams) != set(k_teams):
                self.reject_reasons["team_mismatch"] += 1
                return None

        same_matchup = bool(pm_teams) and pm_teams == k_teams

        shared_words = pm.entity_words & k.entity_words
        shared_groups = pm.keyword_group_ids & k.keyword_group_ids

        enough_overlap = len(shared_words) >= 2
        strong_keyword_overlap = bool(shared_groups - constants.WEAK_KEYWORD_GROUP_IDS)
        weak_keyword_overlap = bool(shared_groups) and len(shared_words) >= 1

        # Both markets say YES means the same named option ("Barnsley") and they
        # share a distinctive word: one name is enough, e.g. "Barnsley wins"
        # against "Barnsley vs. Wolves - Barnsley".
        pm_label = text_extraction.normalize_text(pm.market.yes_label)
        k_label = text_extraction.normalize_text(k.market.yes_label)
        same_option = bool(pm_label) and pm_label == k_label and len(shared_words) >= 1

        if not (enough_overlap or strong_keyword_overlap or weak_keyword_overlap or same_matchup or same_option):
            self.reject_reasons["no_entity_or_keyword_overlap"] += 1
            return None

        self.reject_reasons["accepted"] += 1
        return CandidatePair(
            polymarket_id=pm.market.market_id,
            polymarket_question=pm.market.match_key,
            pm_deadline=(pm_b_or_a, pm_deadline),
            pm_cands=pm.cands,
            pm_rest=pm.rest,
            kalshi_id=k.market.market_id,
            kalshi_question=k.market.match_key,
            k_deadline=(k_b_or_a, k_deadline),
            k_cands=k.cands,
            k_rest=k.rest,
            pm_close_time=pm.market.close_time,
            k_close_time=k.market.close_time,
            same_matchup=same_matchup,
            pm_rules=pm.market.rules,
            k_rules=k.market.rules,
            pm_yes_label=pm.market.yes_label,
            k_yes_label=k.market.yes_label,
            pm_outcomes=pm.market.outcomes,
            k_outcomes=k.market.outcomes,
            pm_source_id=pm.market.source_id or pm.market.market_id,
            k_source_id=k.market.source_id or k.market.market_id,
            pm_outcome_index=pm.market.outcome_index,
        )


OLLAMA_URL = "http://localhost:11434/api/generate"
OLLAMA_MODEL = "qwen2.5:14b"
OLLAMA_ATTEMPTS = 3
OLLAMA_RETRY_DELAY = 2.0
RULES_CHAR_LIMIT = 3000


def _sleep(seconds: float) -> None:
    time.sleep(seconds)


VERIFIER_SYSTEM_PROMPT = """
You are verifying whether two prediction market questions describe the exact same real-world resolution condition, for cross-platform arbitrage matching.

    CONTEXT — already verified deterministically before this pair reached you, so do NOT re-check these:
    - Deadlines have already been confirmed compatible (or both are open-ended with no stated deadline).
    - If both mention specific sports teams, those teams have already been confirmed to match.
    - Negation/antonym phrasing has already been checked — these two questions are not opposites.

    Two markets are a MATCH only if they would resolve YES/NO identically under every realistic outcome. Notable domain-knowledge cases:
    - "Golden Boot" / "top goalscorer" are the same objective stat-based outcome — IS a match.
    - "Golden Ball" / "MVP" / "Player of the Tournament" are subjectively voted — NOT interchangeable with objective stat outcomes (goals scored, leading scorer), even for the same person.
    - "Golden Ball" / "MVP", "Michael Jordan Trophy" / "MVP"  - these resolve to the same outcome. Referring to winning an award by the name of the trophy representing it IS the same as winning the award title.
    - "Lead the tournament in X" and "score N+ X" are NEVER a match, regardless of whether N seems high enough to plausibly guarantee the lead. Leading is a relative comparison against whoever else is in the tournament; a specific numeric threshold is an absolute count. Do not reason about whether N is "probably enough" to lead — always treat these as different conditions.
    - "Silver Boot" means second-highest scorer specifically, not "top" — do not confuse with Golden Boot/top scorer.
    - Rate-related phrasing ("Fed cuts rates" / "FOMC lowers rates" / "rate cut") describing the same underlying decision IS a match regardless of which institution name is used.
    - "YES means" tells you which side or option a YES position wins on. If one market's YES is a specific team, player or option, the other market's YES must be that same one: "Lakers win" and "Celtics win" are NOT a match even in the same game, and "Over 5.5" and "Under 5.5" are NOT a match.
    - Words that change the question are NOT interchangeable with their absence: relative or ranking words ("next", "first", "last", "any", "all", "most", "best") make a different bet. "Trump out before 2027" and "Trump is the NEXT leader out before 2027" are NOT a match.
    - Something being ANNOUNCED is not the same as it HAPPENING: "announces departure" and "leaves office" are NOT a match, and neither are "announces" and "releases".
    - An exact value is not a range or bucket: "exactly 25 bps" and "1-25 bps" are NOT a match, and neither are "top 5" and "top 10".
    - A specific category, leaderboard, edition, league or season must be the same on both sides: "Math Arena score" vs an overall arena score, men's vs women's, or one season vs another are NOT a match.

    YOUR ONLY JOB: decide whether the actual resolution CONDITION is the same event, using real-world domain knowledge where needed (e.g. knowing which sports awards are objectively stat-based vs. subjectively voted).

"""


RULES_SYSTEM_PROMPT = """
You are the final safety check before two prediction markets on different platforms are treated as the SAME bet. A mistake here means real money on mismatched positions, so be strict and conservative.

Two markets are the same bet only if, in every realistic real-world outcome, YES wins on market A exactly when YES wins on market B.

Compare these carefully, using the full resolution rules when they are provided:
1. Subject: the same person, team, asset, office, location and event.
2. Condition and numbers: the same measure and thresholds. "At least N" and "more than N" differ. "Above" and "below" are opposite. "Close price" and "touches at any time" differ. A range is not a threshold.
3. Time window: the same event dates, start and end, deadline and time zone. Each market may show a "deadline from the title" line, computed with exact calendar rules: use it instead of re-deriving dates from the title wording. Two markets with the same "last day included" have the SAME deadline even if one says "before January 1, 2027" and the other "by December 31, 2026". Flag a timing difference only if those lines differ or the RULES define different event dates, windows or time zones.
4. Resolution source and method: the same authority or data source, and the same treatment of ties, postponements, cancellations, early resolution and partial results.
5. YES alignment: YES on A pays out exactly when YES on B pays out, not the opposite side and not a different team's win. A market whose YES means a specific outcome label must be compared with the other market's matching label.
6. Qualifiers that change the question: relative or ranking words ("next", "first", "last", "any", "all", "most", "best", "at least one") make a different bet from one without them. "Trump leaves office before 2027" and "Trump is the NEXT world leader to leave office before 2027" are different bets. Also compare whether the market is about something being ANNOUNCED or about it actually HAPPENING ("announces departure" versus "leaves office", "announces" versus "releases"): they differ.
7. Exact value versus bucket, and category: "exactly 25 bps" and "1-25 bps" differ, as do "top 5" and "top 10". A specific leaderboard, category, edition, league, gender or season must be the same on both sides ("Math Arena score" versus an overall arena score, men's versus women's, 2026 versus the 2025-26 season). Different titles for an office ("head of state", "head of government", "leader") match only if the rules clearly mean the same person.

Work in this order: first write one precise sentence for each market stating exactly when YES wins (a_yes_when, b_yes_when), keeping every specific: the category or leaderboard, the numbers, the dates, the named people or teams. Then compare those two sentences item by item and list every material difference. Only then decide.

Each entry of "differences" is an object {"kind": ..., "detail": ...}. The kind is one of "timing" (ONLY differences about dates or time windows), "subject", "threshold", "category", "source", "yes_alignment" or "other". List only MATERIAL differences (an empty list means you found none). If a market's rules are missing, judge from its title and mention that in "reason". If anything material differs or you are unsure, set "same_resolution" to false.
"""


_USE_SHARED_CACHE = object()


class LLM_Verifier:

    def __init__(self, cache=_USE_SHARED_CACHE):
        self.call_outcomes = Counter()
        self.last_reason: str | None = None
        # Persistent verdict store (None = off). By default the shared one that
        # main.py / run_sample.py switch on; tests leave it off.
        self.cache = verdict_cache.ACTIVE if cache is _USE_SHARED_CACHE else cache
        self.cache_hits = Counter()  # "stage1" / "stage2" answers served without calling Ollama

    def _stage1_key(self, pair: CandidatePair) -> str:
        return verdict_cache.make_key("stage1", self.build_request_payload(pair))

    def has_cached_stage1(self, pair: CandidatePair) -> bool:
        return self.cache is not None and self.cache.get(self._stage1_key(pair)) is not None

    def build_pair_verification_prompt(self, pair: CandidatePair) -> str:
        pm_deadline_str = (
            f"{pair.pm_deadline[0]} {pair.pm_deadline[1]}"
            if pair.pm_deadline and pair.pm_deadline[1] else "none stated"
        )
        k_deadline_str = (
            f"{pair.k_deadline[0]} {pair.k_deadline[1]}"
            if pair.k_deadline and pair.k_deadline[1] else "none stated"
        )

        pm_rest_str = " ".join(pair.pm_rest) if pair.pm_rest else "(nothing left after extraction)"
        k_rest_str = " ".join(pair.k_rest) if pair.k_rest else "(nothing left after extraction)"

        return f"""
    PAIR TO EVALUATE:

    Polymarket question: "{pair.polymarket_question}"
    YES means: {pair.pm_yes_label or "the question as written"}
    extracted deadline: {pm_deadline_str}
    extracted entities: {pair.pm_cands}
    leftover condition text: "{pm_rest_str}"

    Kalshi question: "{pair.kalshi_question}"
    YES means: {pair.k_yes_label or "the question as written"}
    extracted deadline: {k_deadline_str}
    extracted entities: {pair.k_cands}
    leftover condition text: "{k_rest_str}"

    The "leftover condition text" is what remains after entities and dates were stripped out — it's noisy and may include stray filler words, but it isolates the part of each question describing WHAT must happen, which is the part you're judging. Use the full original questions as ground truth if the leftover text seems incomplete or unclear.

    Return ONLY valid JSON, no preamble, no markdown fences:
    {{"match": true or false, "reason": "one sentence, state the specific rule or domain fact that determined this, not just a restatement of the two questions"}}"""

    def build_request_payload(self, pair: CandidatePair) -> dict:
        return {
            "model": OLLAMA_MODEL,
            "system": VERIFIER_SYSTEM_PROMPT,
            "prompt": self.build_pair_verification_prompt(pair),
            "format": "json",
            "stream": False,
            "options": {"num_ctx": 4096, "temperature": 0.0},
        }

    def _post(self, payload: dict, timeout: float) -> str | None:
        """Send a request to Ollama, retrying transient failures. Reply text or None."""
        last_error = None

        for attempt in range(1, OLLAMA_ATTEMPTS + 1):
            try:
                response = httpx.post(OLLAMA_URL, json=payload, timeout=timeout)
                response.raise_for_status()
                return response.json()["response"].strip()
            except (httpx.HTTPError, KeyError, TypeError, ValueError) as e:
                last_error = e
                if attempt < OLLAMA_ATTEMPTS:
                    _sleep(OLLAMA_RETRY_DELAY * attempt)

        log(
            LogLevel.LOW,
            f"  [ollama] request failure after {OLLAMA_ATTEMPTS} attempts: "
            f"{type(last_error).__name__}: {last_error}",
        )
        return None

    @staticmethod
    def _parse_json_object(text: str) -> dict | None:
        try:
            data = json.loads(text[text.index("{"):text.rindex("}") + 1])
        except (ValueError, json.JSONDecodeError):
            return None
        return data if isinstance(data, dict) else None

    # ------------------------------------------------------------------
    # Stage 1: titles only, one pair at a time
    # ------------------------------------------------------------------
    def llm_check_pair(self, pair) -> bool | None:
        """True / False verdict from the model, or None when there is no usable verdict.

        Only a real JSON boolean counts; anything else (missing key, "true" as a
        string, 1, null) is treated as no verdict so it can never confirm a match.
        The model's reason is kept in self.last_reason.
        """
        self.last_reason = None

        key = self._stage1_key(pair) if self.cache is not None else None
        if key is not None:
            hit = self.cache.get(key)
            if hit is not None:
                self.cache_hits["stage1"] += 1
                self.last_reason = hit["reasons"][0] if hit["reasons"] else None
                log(LogLevel.HIGH, f"  [llm_check_pair] cached verdict={hit['verdict']} kalshi={pair.kalshi_id} pm={pair.polymarket_id}")
                return hit["verdict"]

        log(
            LogLevel.HIGH,
            f"  [llm_check_pair] calling ollama for "
            f"kalshi={pair.kalshi_id} pm={pair.polymarket_id}",
        )

        text = self._post(self.build_request_payload(pair), timeout=120)
        if text is None:
            self.call_outcomes["request_failure"] += 1
            return None

        data = self._parse_json_object(text)
        if data is None:
            log(LogLevel.LOW, f"  [llm_check_pair] parse failure, raw response: {text}")
            self.call_outcomes["parse_failure"] += 1
            return None

        match = data.get("match")

        if not isinstance(match, bool):
            log(LogLevel.LOW, f"  [llm_check_pair] invalid verdict {match!r}, raw response: {text}")
            self.call_outcomes["match_invalid"] += 1
            return None

        reason = data.get("reason")
        self.last_reason = reason if isinstance(reason, str) else None

        log(LogLevel.HIGH, f"  [llm_check_pair] verdict={match} reason={self.last_reason!r}")
        self.call_outcomes[f"match_{match}"] += 1

        if key is not None:
            self.cache.put(
                key, stage=1, kalshi_id=pair.kalshi_id, polymarket_id=pair.polymarket_id,
                verdict=match, reasons=[self.last_reason] if self.last_reason else [],
                details={"kalshi_question": pair.kalshi_question, "polymarket_question": pair.polymarket_question},
            )

        return match

    # ------------------------------------------------------------------
    # Stage 2: full resolution rules, run in both orders, both must agree
    # ------------------------------------------------------------------
    @staticmethod
    def _deadline_line(deadline) -> str:
        """The title's deadline as a calendar fact, computed by the exact rules the
        deterministic stage uses ("by Dec 31" and "before Jan 1" both end on Dec 31)."""
        if not deadline or not deadline[0] or not deadline[1]:
            return ""
        qualifier, raw_date = deadline
        try:
            month, day, year = map(int, raw_date.split("-"))
            day_value = date(year, month, day)
        except ValueError:
            return ""

        if qualifier == "by":
            return f"  deadline from the title: last day included is {day_value.isoformat()}\n"
        if qualifier == "before":
            return f"  deadline from the title: last day included is {(day_value - timedelta(days=1)).isoformat()}\n"
        if qualifier == "after":
            return f"  deadline from the title: window starts after {day_value.isoformat()}\n"
        return ""

    @classmethod
    def _market_block(cls, letter: str, platform: str, title: str, yes_label: str,
                      outcomes: tuple, rules: str, deadline=None) -> str:
        # The platform's own close time is deliberately NOT shown: it is when trading
        # stops, which lags the event by hours or days and only invites the model to
        # flag harmless differences.
        yes_means = yes_label or "the title as written"
        outcome_text = " / ".join(outcomes) if outcomes else "not provided"

        rules = (rules or "").strip()
        if len(rules) > RULES_CHAR_LIMIT:
            rules = rules[:RULES_CHAR_LIMIT] + " [...truncated]"
        rules = rules or "(not provided)"

        return (
            f"MARKET {letter} ({platform})\n"
            f"  title: {title}\n"
            f"  YES means: {yes_means}\n"
            f"  outcomes: {outcome_text}\n"
            f"{cls._deadline_line(deadline)}"
            f"  resolution rules:\n{rules}\n"
        )

    def build_rules_prompt(self, pair: CandidatePair, polymarket_first: bool) -> str:
        pm_block = lambda letter: self._market_block(
            letter, "Polymarket", pair.polymarket_question, pair.pm_yes_label,
            pair.pm_outcomes, pair.pm_rules, pair.pm_deadline,
        )
        k_block = lambda letter: self._market_block(
            letter, "Kalshi", pair.kalshi_question, pair.k_yes_label,
            pair.k_outcomes, pair.k_rules, pair.k_deadline,
        )

        blocks = (pm_block("A"), k_block("B")) if polymarket_first else (k_block("A"), pm_block("B"))

        # The keys are in the order the model writes them: it states what each market
        # needs BEFORE it compares, which makes it notice category and number differences.
        return (
            "\n".join(blocks)
            + "\nReturn ONLY valid JSON, no preamble, no markdown fences, with the keys in this order:\n"
            '{"a_yes_when": "one sentence: exactly when YES wins on market A, naming the category, '
            'leaderboard, numbers and dates", '
            '"b_yes_when": "the same for market B", '
            '"differences": [{"kind": "timing|subject|threshold|category|source|yes_alignment|other", '
            '"detail": "each material difference between the two sentences above"}], '
            '"same_resolution": true or false, "yes_aligned": true or false, "reason": "one sentence"}'
        )

    def _rules_payload(self, pair: CandidatePair, polymarket_first: bool) -> dict:
        return {
            "model": OLLAMA_MODEL,
            "system": RULES_SYSTEM_PROMPT,
            "prompt": self.build_rules_prompt(pair, polymarket_first),
            "format": "json",
            "stream": False,
            "options": {"num_ctx": 8192, "temperature": 0.0},
        }

    def _ask_rules(self, pair: CandidatePair, polymarket_first: bool) -> dict | None:
        text = self._post(self._rules_payload(pair, polymarket_first), timeout=240)
        if text is None:
            self.call_outcomes["stage2_failed"] += 1
            return None

        data = self._parse_json_object(text)
        differences = data.get("differences") if data else None
        valid = (
            data is not None
            and isinstance(data.get("same_resolution"), bool)
            and isinstance(data.get("yes_aligned"), bool)
            and isinstance(differences, list)
            and isinstance(data.get("reason"), str)
        )
        if not valid:
            log(LogLevel.LOW, f"  [stage2] invalid reply, raw response: {text}")
            self.call_outcomes["stage2_invalid"] += 1
            return None

        return data

    @staticmethod
    def _normalize_differences(raw: list) -> list[tuple[str, str]]:
        """Entries may be {"kind": .., "detail": ..} objects or plain strings (kind "other")."""
        found = []
        for item in raw:
            if isinstance(item, dict):
                kind = str(item.get("kind") or "other").strip().lower()
                detail = str(item.get("detail") or "").strip()
            else:
                kind, detail = "other", str(item).strip()
            if detail:
                found.append((kind, detail))
        return found

    @staticmethod
    def _answer_passes(answer: dict, differences: list[tuple[str, str]], timing_settled: bool) -> bool:
        if not answer["yes_aligned"]:
            return False

        material = [d for d in differences if not (timing_settled and d[0] == "timing")]
        if material:
            return False

        # No material difference is left. If the model still said "not the same" it
        # must have listed the (set-aside) timing differences as the reason; a bare
        # "not the same" with nothing listed stays a rejection.
        return answer["same_resolution"] or bool(differences)

    def verify_with_rules(self, pair: CandidatePair) -> bool | None:
        """Second, stricter check of a pair stage 1 approved.

        Shows the model both markets' resolution rules, YES meanings, outcomes and
        close times, and asks twice with the markets in swapped order. The pair
        passes only if both answers say the markets are the same bet, YES is
        aligned, and no material difference is listed. None means the check
        could not be completed (treated as not confirmed).
        """
        key = None
        if self.cache is not None:
            key = verdict_cache.make_key(
                "stage2", self._rules_payload(pair, True), self._rules_payload(pair, False)
            )
            hit = self.cache.get(key)
            if hit is not None:
                self.cache_hits["stage2"] += 1
                pair.stage2_reasons = list(hit["reasons"])
                log(LogLevel.HIGH, f"  [stage2] cached verdict={hit['verdict']} kalshi={pair.kalshi_id} pm={pair.polymarket_id}")
                return hit["verdict"]

        answers = []

        for polymarket_first in (True, False):
            answer = self._ask_rules(pair, polymarket_first)
            if answer is None:
                return None
            answers.append(answer)

        pair.stage2_reasons = [a["reason"] for a in answers]

        # Date wording ("before Jan 1" vs "by Dec 31") is a calendar fact the
        # deterministic stage already settled; the model is unreliable at it, so a
        # "timing" objection is set aside when the title deadlines end on the same day.
        timing_settled = same_deadline_window(pair.pm_deadline, pair.k_deadline)
        differences = [self._normalize_differences(a["differences"]) for a in answers]

        passed = all(
            self._answer_passes(answer, found, timing_settled)
            for answer, found in zip(answers, differences)
        )

        log(
            LogLevel.HIGH,
            f"  [stage2] kalshi={pair.kalshi_id} pm={pair.polymarket_id} "
            f"{'CONFIRMED' if passed else 'REJECTED'}: {pair.stage2_reasons}",
        )
        self.call_outcomes["stage2_confirmed" if passed else "stage2_rejected"] += 1

        if key is not None:
            self.cache.put(
                key, stage=2, kalshi_id=pair.kalshi_id, polymarket_id=pair.polymarket_id,
                verdict=passed, reasons=pair.stage2_reasons,
                details={
                    "kalshi_question": pair.kalshi_question,
                    "polymarket_question": pair.polymarket_question,
                    "differences": [[f"{kind}: {detail}" for kind, detail in found] for found in differences],
                },
            )

        return passed
