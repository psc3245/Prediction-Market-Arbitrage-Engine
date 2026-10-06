from enum import Enum
from dataclasses import dataclass
from datetime import datetime
from typing import NamedTuple
import re
from collections import defaultdict
import util.constants as constants
import util.text_extraction as text_extraction


class MarketType(Enum):
    KALSHI = 1
    POLYMARKET = 2


@dataclass
class Market:
    market_type: MarketType
    market_id: str
    question: str
    match_key: str
    url: str
    close_time: datetime | None = None
    rules: str = ""
    yes_label: str = ""
    outcomes: tuple[str, ...] = ()
    source_id: str = ""
    outcome_index: int = 0


@dataclass
class ProcessedMarket:
    market: Market
    deadline: tuple[str, str, list] | None
    cands: list[str]
    rest: list[str]
    keyword_group_ids: set[int]
    professional_matchup: tuple[str, str] | None
    negation: int
    numeric_thresholds: list[tuple[float, str | None]]
    entity_words: frozenset[str]

    def __eq__(self, other):
        if not isinstance(other, ProcessedMarket):
            return NotImplemented

        return (
            self.market.market_type,
            self.market.market_id
        ) == (
            other.market.market_type,
            other.market.market_id
        )

    def __hash__(self):
        return hash((
            self.market.market_type,
            self.market.market_id
        ))


class MarketPreprocessor:

    def __init__(self, nlp):
        self.NLP = nlp

    def preprocess(self, market_old) -> ProcessedMarket:
        market_type = MarketType.KALSHI if market_old.platform == "kalshi" else MarketType.POLYMARKET
        market = Market(
            market_type=market_type,
            market_id=market_old.market_id,
            question=market_old.question,
            match_key=market_old.match_key,
            url=market_old.url,
            close_time=getattr(market_old, "close_time", None),
            rules=getattr(market_old, "rules", "") or "",
            yes_label=getattr(market_old, "yes_label", "") or "",
            outcomes=tuple(getattr(market_old, "outcomes", ()) or ()),
            source_id=getattr(market_old, "source_id", "") or "",
            outcome_index=getattr(market_old, "outcome_index", 0) or 0,
        )

        key = market.match_key

        deadline = text_extraction.get_deadline(key)
        cands = text_extraction.get_candidates(key, self.NLP)
        rest = text_extraction.get_whats_left(key, deadline, cands)

        return ProcessedMarket(
            market=market,
            deadline=deadline,
            cands=cands,
            rest=rest,
            keyword_group_ids=text_extraction.get_keyword_group_ids(key),
            professional_matchup=text_extraction.check_professional_matchup(key),
            negation=text_extraction.negation_parity(key),
            numeric_thresholds=text_extraction.extract_numeric_thresholds(key),
            entity_words=text_extraction.entity_words(cands) | text_extraction.proper_noun_words(key),
        )


class LookupRow(NamedTuple):
    professional_matchup: int
    entity_overlap: int
    keyword_group_overlap: int
    market: ProcessedMarket


class LookupTable:

    def __init__(self):
        self.kalshi_by_entity = defaultdict(list)
        self.pm_by_entity = defaultdict(list)

        self.kalshi_by_keyword_group = defaultdict(list)
        self.pm_by_keyword_group = defaultdict(list)

        self.kalshi_by_pro_matchup = defaultdict(list)
        self.pm_by_pro_matchup = defaultdict(list)

    def add(self, market: ProcessedMarket):
        if market.market.market_type == MarketType.KALSHI:
            self.kalshi_add(market)
        else:
            self.pm_add(market)

    def kalshi_add(self, market: ProcessedMarket):
        self._add(
            market,
            self.kalshi_by_entity,
            self.kalshi_by_keyword_group,
            self.kalshi_by_pro_matchup,
        )

    def pm_add(self, market: ProcessedMarket):
        self._add(
            market,
            self.pm_by_entity,
            self.pm_by_keyword_group,
            self.pm_by_pro_matchup,
        )

    def _add(self, market, entity_index, group_index, matchup_index):
        for key in self._entity_keys(market):
            entity_index[key].append(market)

        for group_id in market.keyword_group_ids:
            group_index[group_id].append(market)

        if market.professional_matchup:
            matchup_index[
                text_extraction.normalize_teams_names(market.professional_matchup)
            ].append(market)

    def normalize_entity(self, entity: str) -> str:
        entity = entity.lower()
        entity = re.sub(r'[^\w\s]', ' ', entity)
        return entity.strip()

    def _entity_keys(self, market: ProcessedMarket) -> set[str]:
        """Index keys for a market's entities, skipping generic event names."""
        return {
            self.normalize_entity(c)
            for c in market.cands
            if not text_extraction.is_generic_entity(c)
        }

    # Candidates from the opposite platform, from any of:
    #   1. shared entities
    #   2. shared STRONG keyword groups (weak groups are too generic to
    #      pair markets on their own, so they never create candidates)
    #   3. the same two-team professional matchup
    def lookup_by_market(
        self,
        market: ProcessedMarket
    ) -> set[ProcessedMarket]:

        candidates = set()

        if market.market.market_type == MarketType.KALSHI:
            entity_index = self.pm_by_entity
            group_index = self.pm_by_keyword_group
        else:
            entity_index = self.kalshi_by_entity
            group_index = self.kalshi_by_keyword_group

        for key in self._entity_keys(market):
            candidates.update(entity_index.get(key, ()))

        for group_id in market.keyword_group_ids - constants.WEAK_KEYWORD_GROUP_IDS:
            candidates.update(group_index.get(group_id, ()))

        candidates.update(self.lookup_by_pro_matchup(market))

        return candidates

    # Candidates sorted by matching strength: a shared matchup beats shared
    # entities, which beat shared keyword groups.
    def sorted_lookup_by_market(
        self,
        market: ProcessedMarket
    ) -> list[LookupRow]:

        market_entities = self._entity_keys(market)

        market_matchup = (
            text_extraction.normalize_teams_names(market.professional_matchup)
            if market.professional_matchup
            else None
        )

        rows = []

        for candidate in self.lookup_by_market(market):
            candidate_entities = self._entity_keys(candidate)

            same_matchup = int(
                market_matchup is not None
                and candidate.professional_matchup is not None
                and text_extraction.normalize_teams_names(
                    candidate.professional_matchup
                ) == market_matchup
            )

            rows.append(LookupRow(
                same_matchup,
                len(candidate_entities & market_entities),
                len(candidate.keyword_group_ids & market.keyword_group_ids),
                candidate,
            ))

        rows.sort(key=lambda r: r[:3], reverse=True)

        return rows

    def lookup_by_pro_matchup(
        self,
        market: ProcessedMarket
    ) -> list[ProcessedMarket]:

        if market.professional_matchup is None:
            return []

        matchup = text_extraction.normalize_teams_names(
            market.professional_matchup
        )

        if market.market.market_type == MarketType.KALSHI:
            return self.pm_by_pro_matchup.get(matchup, [])

        return self.kalshi_by_pro_matchup.get(matchup, [])
