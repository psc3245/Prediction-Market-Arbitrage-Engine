from abc import abstractmethod, ABC
from dataclasses import dataclass
from datetime import datetime


class MarketClient(ABC):
    # False when the last list_all_markets() stopped early (network trouble),
    # so callers know the returned list is partial.
    complete: bool = True

    @abstractmethod
    async def list_all_markets(self):
        pass


@dataclass
class Market:
    platform: str
    market_id: str
    question: str
    match_key: str
    close_time: datetime | None
    url: str
    # Resolution rules / description as published by the platform.
    rules: str = ""
    # What a YES position means when the title alone does not say (a team,
    # a threshold). Empty for plain Yes/No markets.
    yes_label: str = ""
    # All outcome labels, e.g. ("Yes", "No") or ("Lakers", "Celtics").
    outcomes: tuple[str, ...] = ()
    # The platform's own market id, and which of its outcomes this market's YES
    # is. They differ from market_id / 0 only for virtual markets split out of a
    # multi-outcome market (market_id is then "<source_id>:<outcome_index>").
    source_id: str = ""
    outcome_index: int = 0
