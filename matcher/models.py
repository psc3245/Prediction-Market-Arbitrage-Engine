from abc import abstractmethod
from dataclasses import dataclass
from datetime import datetime

class MarketClient:
    @abstractmethod
    async def list_all_markets(self):
        pass
    
    
@dataclass
class Market:
    platform: str
    market_id: str
    question: str
    match_key: str
    volume_24h: float
    liquidity: float
    close_time: datetime
    url: str