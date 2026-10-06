import json
import re
from urllib.parse import urlencode

import httpx

from models import Market, MarketClient
from util.log import log, LogLevel
from market_collection.common import (
    iter_pages, parse_iso, to_float, utc_now, window,
)

PM_URL = "https://gamma-api.polymarket.com/markets/keyset"
PAGE_SIZE = 100
MIN_VOLUME_24H = 10
MIN_LIQUIDITY = 500
PROGRESS_EVERY_PAGES = 100
_OVER_UNDER = re.compile(r"\b(?:o/u|over\s*/\s*under)\b", re.IGNORECASE)


class PMClient(MarketClient):
    def __init__(self, client: httpx.AsyncClient | None = None):
        self._injected_client = client
        self.complete = True
        self.skipped = 0

    def build_url(self, cursor: str | None, start, end) -> str:
        # The server applies these filters; every market is re-checked in
        # pm_clob_to_market, so a parameter the API ignored cannot let junk through.
        params = {
            "limit": PAGE_SIZE,
            "closed": "false",
            "liquidity_num_min": MIN_LIQUIDITY,
            "end_date_min": start.strftime("%Y-%m-%dT%H:%M:%SZ"),
            "end_date_max": end.strftime("%Y-%m-%dT%H:%M:%SZ"),
        }
        if cursor:
            params["after_cursor"] = cursor
        return f"{PM_URL}?{urlencode(params)}"

    async def list_all_markets(self) -> list[Market]:
        self.complete = True
        self.skipped = 0
        status = {"complete": True}
        markets: dict[str, Market] = {}
        start, end = window()
        client = self._injected_client or httpx.AsyncClient(timeout=20)
        begun = utc_now()
        pages = 0
        seen = 0

        try:
            async for data in iter_pages(
                client,
                lambda cursor: self.build_url(cursor, start, end),
                lambda data: data.get("next_cursor"),
                label="pm_client",
                status=status,
            ):
                pages += 1
                for raw in data.get("markets") or []:
                    seen += 1
                    try:
                        parsed = self.pm_clob_to_markets(raw, start, end)
                    except (KeyError, TypeError, ValueError, AttributeError) as e:
                        self.skipped += 1
                        log(LogLevel.HIGH, f"[pm_client] skipping malformed market: {type(e).__name__}: {e}")
                        continue
                    for market in parsed:
                        markets[market.market_id] = market

                if pages % PROGRESS_EVERY_PAGES == 0:
                    log(LogLevel.LOW, f"[pm_client] page {pages}: scanned {seen:,}, kept {len(markets):,}")
        finally:
            if self._injected_client is None:
                await client.aclose()

        self.complete = status["complete"]
        log(
            LogLevel.LOW,
            f"[pm_client] done: {len(markets):,} markets kept of {seen:,} scanned across {pages} pages "
            f"({self.skipped} malformed skipped) in {(utc_now() - begun).seconds}s"
            + ("" if self.complete else "  ** PARTIAL: fetching stopped early **"),
        )
        return list(markets.values())

    @staticmethod
    def parse_outcomes(raw) -> tuple[str, ...]:
        """Polymarket sends outcomes as a JSON-encoded string, e.g. '["Yes", "No"]'."""
        if isinstance(raw, str):
            try:
                raw = json.loads(raw)
            except ValueError:
                return ()
        if not isinstance(raw, list):
            return ()
        return tuple(str(item) for item in raw)

    @staticmethod
    def option_title(question: str, outcome: str) -> str:
        """Title of the binary market 'YES = this outcome' split out of a multi-outcome market."""
        if outcome.strip().lower() in ("over", "under"):
            # "Team A vs. Team B: O/U 5.5" -> "Team A vs. Team B: Over 5.5", so the
            # direction sits next to the number where threshold extraction reads it.
            replaced, count = _OVER_UNDER.subn(outcome.strip(), question)
            if count:
                return replaced
        return f"{question} - {outcome}"

    def pm_clob_to_markets(self, d: dict, start=None, end=None) -> list[Market]:
        """One platform market -> its binary markets.

        A Yes/No market is already binary and yields itself. A market whose
        outcomes are anything else (a moneyline, a spread, Over/Under, Up/Down) is
        really one proposition per outcome, so it is split into one virtual binary
        market per outcome: YES = that outcome. Their ids are "<id>:<outcome index>".
        """
        market_id = d.get("id")
        title = (d.get("question") or "").strip()
        if market_id is None or not title:
            return []

        if d.get("closed") or d.get("archived") or d.get("active") is False:
            return []
        if d.get("acceptingOrders") is False:
            return []

        if to_float(d.get("volume24hr")) < MIN_VOLUME_24H:
            return []

        liquidity = to_float(d.get("liquidityNum"), default=to_float(d.get("liquidity")))
        if liquidity <= MIN_LIQUIDITY:
            return []

        close_time = parse_iso(d.get("endDate"))
        if close_time is None:
            return []
        if start is not None and not (start <= close_time <= end):
            return []

        sub_title = (d.get("groupItemTitle") or "").strip()

        if sub_title and sub_title.lower() not in title.lower():
            match_key = f"{title} - {sub_title}"
        else:
            match_key = title

        outcomes = self.parse_outcomes(d.get("outcomes"))

        rules = (d.get("description") or "").strip()
        source = (d.get("resolutionSource") or "").strip()
        if source:
            rules = f"{rules}\nResolution source: {source}".strip()

        source_id = str(market_id)

        if tuple(o.lower() for o in outcomes) == ("yes", "no"):
            return [Market(
                platform="polymarket", market_id=source_id, question=title, match_key=match_key,
                close_time=close_time, url="", rules=rules, yes_label="", outcomes=outcomes,
                source_id=source_id, outcome_index=0,
            )]

        # Fewer than two labelled outcomes cannot be turned into a proposition.
        if len(outcomes) < 2:
            return []

        virtual = []
        for index, outcome in enumerate(outcomes):
            outcome = outcome.strip()
            if not outcome:
                continue
            others = [o for i, o in enumerate(outcomes) if i != index]
            other = others[0] if len(others) == 1 else "Any other outcome"

            virtual.append(Market(
                platform="polymarket",
                market_id=f"{source_id}:{index}",
                question=self.option_title(title, outcome),
                match_key=self.option_title(match_key, outcome),
                close_time=close_time,
                url="",
                rules=f"{rules}\nThis market is YES when the outcome \"{outcome}\" wins; NO otherwise.".strip(),
                yes_label=outcome,
                outcomes=(outcome, other),
                source_id=source_id,
                outcome_index=index,
            ))

        return virtual
