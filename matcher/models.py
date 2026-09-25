from abc import abstractmethod, ABC
from dataclasses import dataclass
from datetime import datetime

class MarketClient(ABC):
    @abstractmethod
    async def list_all_markets(self):
        pass
    
    
@dataclass
class Market:
    platform: str
    market_id: str
    question: str
    match_key: str
    close_time: datetime
    url: str