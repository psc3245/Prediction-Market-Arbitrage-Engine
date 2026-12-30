import re
from urllib.parse import urlencode

import httpx

from util import games
from util.log import log, LogLevel
from market_collection.common import (
    Market, MarketClient, iter_pages, parse_iso, to_float, utc_now, window,
)

KALSHI_URL = "https://external-api.kalshi.com/trade-api/v2/markets"
VOLUME_THRESHOLD = 1
PAGE_SIZE = 1000
_PAYOUT_SCHEDULE = re.compile(r"\beach (?:yes|no) contract pays\b|\blinear payout\b", re.IGNORECASE)


class KalshiClient(MarketClient):
    def __init__(self, client: httpx.AsyncClient | None = None):
        self._injected_client = client
        self.complete = True
        self.skipped = 0

    def build_url(self, cursor: str | None, start, end) -> str:
        params = {
            "status": "open",
            "mve_filter": "exclude",
            "min_close_ts": int(start.timestamp()),
            "max_close_ts": int(end.timestamp()),
            "limit": PAGE_SIZE,
        }
        if cursor:
            params["cursor"] = cursor
        return f"{KALSHI_URL}?{urlencode(params)}"

    async def list_all_markets(self) -> list[Market]:
        self.complete = True
        self.skipped = 0
        status = {"complete": True}
        markets: dict[str, Market] = {}
        start, end = window()
        client = self._injected_client or httpx.AsyncClient(timeout=20)
        begun = utc_now()

        try:
            async for data in iter_pages(
                client,
                lambda cursor: self.build_url(cursor, start, end),
                lambda data: data.get("cursor"),
                label="kalshi_client",
                status=status,
            ):
                for raw in data.get("markets") or []:
                    try:
                        market = self.kalshi_to_market(raw, start, end)
                    except (KeyError, TypeError, ValueError, AttributeError) as e:
                        self.skipped += 1
                        log(LogLevel.HIGH, f"[kalshi_client] skipping malformed market: {type(e).__name__}: {e}")
                        continue
                    if market:
                        markets[market.market_id] = market
        finally:
            if self._injected_client is None:
                await client.aclose()

        self.complete = status["complete"]
        log(
            LogLevel.LOW,
            f"[kalshi_client] done: {len(markets)} markets kept "
            f"({self.skipped} malformed skipped) in {(utc_now() - begun).seconds}s"
            + ("" if self.complete else "  ** PARTIAL: fetching stopped early **"),
        )
        return list(markets.values())

    def kalshi_to_market(self, d: dict, start=None, end=None) -> Market | None:
        if d.get("mve_collection_ticker"):
            return None
        if d.get("primary_participant_key"):
            return None
        # "Each Yes contract pays per point scored": a payout schedule, not a yes/no bet.
        if _PAYOUT_SCHEDULE.search(d.get("rules_primary") or ""):
            return None
        if to_float(d.get("volume_24h_fp")) < VOLUME_THRESHOLD:
            return None

        ticker = d.get("ticker")
        title = (d.get("title") or "").strip()
        if not ticker or not title:
            return None

        close_time = parse_iso(d.get("close_time"))
        if close_time is None:
            return None
        if start is not None and not (start <= close_time <= end):
            return None

        sub_title = (d.get("yes_sub_title") or "").strip()

        if sub_title and sub_title.lower() not in title.lower():
            match_key = f"{title} - {sub_title}"
        else:
            match_key = title

        # Game titles do not name the game ("Michigan St. wins"); the rules do.
        match_key = games.game_key(d.get("rules_primary")) or match_key

        rules = "\n".join(
            part.strip() for part in (d.get("rules_primary"), d.get("rules_secondary")) if part and part.strip()
        )

        unique_parts = []
        for part in (title, sub_title, (d.get("rules_primary") or "").strip()):
            if part and part not in unique_parts:
                unique_parts.append(part)

        return Market(
            platform="kalshi",
            market_id=ticker,
            question=" - ".join(unique_parts).strip(),
            match_key=match_key,
            close_time=close_time,
            url=f"https://kalshi.com/markets/{ticker}",
            rules=rules,
            yes_label=sub_title,
            outcomes=("Yes", "No"),
            source_id=ticker,
            outcome_index=0,
        )
