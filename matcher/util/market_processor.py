from enum import Enum
from dataclasses import dataclass
import re
from collections import defaultdict
import util.constants as constants
import util.text_extraction as text_extraction


class MarketType(Enum):
    KALSHI = 1
    POLYMARKET = 2
    
# dataclass the input should follow, will eventually be moved into a models class    
@dataclass
class Market:
    market_type: MarketType
    market_id: str
    question: str
    match_key: str
    url: str

@dataclass
class ProcessedMarket:
    market: Market
    deadline: tuple[str, str, str] | None
    cands: list[str]
    rest: list[str]
    keyword_group_ids: set[int]
    professional_matchup: tuple[str, str] | None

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
        market_id = market_old.market_id
        question = market_old.question
        match_key = market_old.match_key
        url = market_old.url
        market = Market(market_type=market_type, market_id=market_id, 
                        question=question, match_key=match_key, url=url)
        
        deadline = text_extraction.get_deadline(market.match_key)

        cands = text_extraction.get_candidates(market.match_key, self.NLP)

        rest = text_extraction.get_whats_left(market.match_key, deadline, cands)

        keyword_group_ids = self.get_keyword_group_ids(market.match_key)
        
        professional_matchup = text_extraction.check_professional_matchup(market.match_key)

        return ProcessedMarket(
            market=market,
            deadline=deadline,
            cands=cands,
            rest=rest,
            keyword_group_ids=keyword_group_ids,
            professional_matchup=professional_matchup
        )

    def question_matches_keyword_group(
        self,
        question: str,
        keyword_group: set[str]
    ) -> bool:
        normalized_question = text_extraction.normalize_text(question)

        for keyword in keyword_group:
            normalized_keyword = text_extraction.normalize_text(keyword)

            pattern = rf"\b{re.escape(normalized_keyword)}\b"
            if re.search(pattern, normalized_question):
                return True

        return False

    def get_keyword_group_ids(self, question: str) -> set[int]:
        group_ids = set()

        for i, group in enumerate(constants.KEYWORD_GROUPS):
            if self.question_matches_keyword_group(question, group):
                group_ids.add(i)

        return group_ids
    
      
    
class LookupTable:

    def __init__(self):
        self.kalshi_by_entity = defaultdict(list)
        self.pm_by_entity = defaultdict(list)

        self.kalshi_by_keyword_group = defaultdict(list)
        self.pm_by_keyword_group = defaultdict(list)
        
        self.kalshi_by_pro_matchup = defaultdict(list)
        self.pm_by_pro_matchup = defaultdict(list)
        

    # Single entry point.
    def add(self, market: ProcessedMarket):
        if market.market.market_type == MarketType.KALSHI:
            self.kalshi_add(market)
        else:
            self.pm_add(market)

    def kalshi_add(self, market: ProcessedMarket):
        for cand in market.cands:
            self.kalshi_by_entity[self.normalize_entity(cand)].append(market)

        for group_id in market.keyword_group_ids:
            self.kalshi_by_keyword_group[group_id].append(market)
            
        if market.professional_matchup:
            self.kalshi_by_pro_matchup[text_extraction.normalize_teams_names(market.professional_matchup)].append(market)

    def pm_add(self, market: ProcessedMarket):
        for cand in market.cands:
            self.pm_by_entity[self.normalize_entity(cand)].append(market)

        for group_id in market.keyword_group_ids:
            self.pm_by_keyword_group[group_id].append(market)
            
        if market.professional_matchup:
            self.pm_by_pro_matchup[text_extraction.normalize_teams_names(market.professional_matchup)].append(market)
            
    def normalize_entity(self, entity: str) -> str:
        entity = entity.lower()
        entity = re.sub(r'[^\w\s]', ' ', entity)
        return entity.strip()

    # Return all markets from a specific broker that
    # contain a particular entity.
    def lookup_by_entity(
        self,
        entity: str,
        type: MarketType
    ) -> list[ProcessedMarket]:

        if type == MarketType.KALSHI:
            return self.kalshi_by_entity[self.normalize_entity(entity)]

        return self.pm_by_entity[self.normalize_entity(entity)]

    # Return all markets from a specific broker that
    # belong to a particular keyword group.
    def lookup_by_keyword_group(
        self,
        group_id: int,
        type: MarketType
    ) -> list[ProcessedMarket]:

        if type == MarketType.KALSHI:
            return self.kalshi_by_keyword_group[group_id]

        return self.pm_by_keyword_group[group_id]

    # Return all markets from the opposite broker that
    # may potentially match this market.
    #
    # Candidates come from either:
    #   1. shared entities
    #   2. shared keyword groups
    #
    # The set automatically removes duplicates when a market
    # matches through both mechanisms.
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

        for cand in market.cands:
            candidates.update(entity_index[self.normalize_entity(cand)])

        for group_id in market.keyword_group_ids:
            candidates.update(group_index[group_id])

        candidates.update(self.lookup_by_pro_matchup(market))

        return candidates

    # Return candidate markets sorted by matching strength.
    #
    # Entity overlap is kept separate from keyword-group overlap
    # because an exact/shared entity is generally a stronger signal
    # than merely belonging to the same broad keyword group.
    def sorted_lookup_by_market(
        self,
        market: ProcessedMarket
    ) -> list[tuple[int, int, int, ProcessedMarket]]:

        candidates = self.lookup_by_market(market)

        ret = []

        market_entities = {
            self.normalize_entity(c)
            for c in market.cands
        }

        market_pro_matchup = (
            text_extraction.normalize_teams_names(market.professional_matchup)
            if market.professional_matchup
            else None
        )

        for candidate in candidates:
            candidate_entities = {
                self.normalize_entity(c)
                for c in candidate.cands
            }

            entity_overlap = len(
                candidate_entities & market_entities
            )

            keyword_group_overlap = len(
                candidate.keyword_group_ids
                & market.keyword_group_ids
            )

            professional_matchup = int(
                market_pro_matchup is not None
                and candidate.professional_matchup is not None
                and text_extraction.normalize_teams_names(
                    candidate.professional_matchup
                ) == market_pro_matchup
            )

            ret.append((
                professional_matchup,
                entity_overlap,
                keyword_group_overlap,
                candidate
            ))

        ret.sort(
            key=lambda x: (x[0], x[1], x[2]),
            reverse=True
        )

        return ret
    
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
            return self.pm_by_pro_matchup[matchup]

        return self.kalshi_by_pro_matchup[matchup]