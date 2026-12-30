"""Polymarket US (the CFTC-regulated exchange, gateway.polymarket.us), not the international site.

Docs: https://docs.polymarket.us/api-reference/market/overview. No API key is needed.
A market is ONE instrument, identified by its slug, which is also what the order-book
WebSocket subscribes to. Buying it is the "long" side of `marketSides`, selling it the short side.
"""
import asyncio
import re
from urllib.parse import urlencode

import httpx

from util import games
from util.log import log, LogLevel
from market_collection.common import (
    FetchError, Market, MarketClient, get_json, parse_iso, utc_now, window,
)

PM_URL = "https://gateway.polymarket.us/v1/markets"
PAGE_SIZE = 500  # the server's maximum
# Paging is by offset over a live list: when a market closes, later ones move up. Pages
# overlap by this many rows so that none is skipped (duplicates are dropped by slug).
PAGE_OVERLAP = 25
CONCURRENT_PAGES = 4  # the API allows 25 requests/s
MAX_PAGES = 2000

LONG, SHORT = 0, 1

_SPREAD = re.compile(r"^.+? covers an? [+-]?[\d.]+[ -](?P<unit>\w+) spread\b", re.IGNORECASE)
_WINNER_OF = re.compile(r"will settle to the winner of (?=the )", re.IGNORECASE)
_QUESTION_DATE = re.compile(r"\s*\b(?:scheduled for|on) (?:[A-Z][a-z]{2,8}\.? \d{1,2}|\d{4}-\d\d-\d\d)\b.*?(?=\?|$| end in)")

_IN_THE_MATCH = re.compile(r" in the (?:(?! in the ).)*? (?:match|game)$")


class PMClient(MarketClient):
    def __init__(self, client: httpx.AsyncClient | None = None):
        self._injected_client = client
        self.complete = True
        self.skipped = 0

    def build_url(self, offset: int, start, end) -> str:
        # The server applies these filters; every market is re-checked in to_markets.
        params = {
            "limit": PAGE_SIZE,
            "offset": offset,
            "active": "true",
            "closed": "false",
            "archived": "false",
            "orderBy": "id",
            "orderDirection": "asc",
            "endDateMin": start.strftime("%Y-%m-%dT%H:%M:%SZ"),
            "endDateMax": end.strftime("%Y-%m-%dT%H:%M:%SZ"),
        }
        return f"{PM_URL}?{urlencode(params)}"

    async def _pages(self, client, start, end):
        """Yield pages until one is not full. A page that cannot be fetched marks the list partial."""
        for first in range(0, MAX_PAGES, CONCURRENT_PAGES):
            pages = await asyncio.gather(*(
                get_json(client, self.build_url(n * (PAGE_SIZE - PAGE_OVERLAP), start, end), label=f"pm_client page {n + 1}")
                for n in range(first, first + CONCURRENT_PAGES)
            ), return_exceptions=True)

            for page in pages:
                if isinstance(page, FetchError):
                    log(LogLevel.LOW, f"[pm_client] WARNING: {page}; stopping with partial results")
                    self.complete = False
                    return
                if isinstance(page, BaseException):
                    raise page
                raw = page.get("markets") or []
                yield raw
                if len(raw) < PAGE_SIZE:
                    return

        log(LogLevel.LOW, f"[pm_client] WARNING: stopped after {MAX_PAGES} pages")
        self.complete = False

    async def list_all_markets(self) -> list[Market]:
        self.complete = True
        self.skipped = 0
        markets: dict[str, Market] = {}
        start, end = window()
        client = self._injected_client or httpx.AsyncClient(timeout=30)
        begun = utc_now()
        seen = set()

        try:
            async for page in self._pages(client, start, end):
                for raw in page:
                    try:
                        if raw["slug"] in seen:
                            continue
                        seen.add(raw["slug"])
                        parsed = self.to_markets(raw, start, end)
                    except (KeyError, TypeError, ValueError, AttributeError) as e:
                        self.skipped += 1
                        log(LogLevel.HIGH, f"[pm_client] skipping malformed market: {type(e).__name__}: {e}")
                        continue
                    for market in parsed:
                        markets[market.market_id] = market
        finally:
            if self._injected_client is None:
                await client.aclose()

        log(
            LogLevel.LOW,
            f"[pm_client] done: {len(markets):,} markets kept of {len(seen):,} scanned "
            f"({self.skipped} malformed skipped) in {(utc_now() - begun).seconds}s"
            + ("" if self.complete else "  ** PARTIAL: fetching stopped early **"),
        )
        return list(markets.values())

    @staticmethod
    def sides(d: dict) -> tuple[dict, dict] | None:
        """(long, short). The `outcomes` string is NOT in this order, so it is never used."""
        sides = d.get("marketSides") or []
        long = [s for s in sides if s.get("long") is True]
        short = [s for s in sides if s.get("long") is False]
        return (long[0], short[0]) if len(long) == len(short) == 1 else None

    def to_markets(self, d: dict, start=None, end=None) -> list[Market]:
        """One instrument -> the binary propositions a Kalshi YES could be equal to.

        Usually that is the long side. A two-team winner market gives one per team, and a
        spread gives "<favourite> wins by over X", which is the short side when the
        instrument is the underdog's +X. Short-side ids are "<slug>:1".
        """
        slug = d["slug"]
        question = (d.get("question") or "").strip()
        title = (d.get("title") or "").strip()
        if not slug or not question:
            return []

        if d.get("closed") or d.get("archived") or d.get("hidden") or d.get("active") is False:
            return []
        if d.get("status", "MARKET_STATUS_OPEN") != "MARKET_STATUS_OPEN":
            return []
        # The API publishes no volume or liquidity. A market quoted on both sides is a live one.
        if not d.get("bestBidQuote") or not d.get("bestAskQuote"):
            return []

        close_time = parse_iso(d.get("endDate"))
        if close_time is None or (start is not None and not (start <= close_time <= end)):
            return []

        sides = self.sides(d)
        if sides is None:
            return []

        terms = d.get("assetPriceTerms") or {}
        # Up/Down windows last minutes to a day: they are over before a run finishes.
        if terms.get("marketType") == "ASSET_PRICE_MARKET_TYPE_UP_DOWN":
            return []

        rules = (d.get("description") or "").strip()
        kind = d.get("sportsMarketTypeV2") or ""

        def build(side: int, key: str, yes_label: str, outcomes=("Yes", "No")) -> Market:
            meaning = f"\nHere YES means: {key}." if outcomes != ("Yes", "No") else ""
            return Market(
                platform="polymarket",
                market_id=slug if side == LONG else f"{slug}:{side}",
                question=key,
                match_key=key,
                close_time=close_time,
                url="",
                rules=f"{rules}{meaning}",
                yes_label=yes_label,
                outcomes=outcomes,
                source_id=slug,
                outcome_index=side,
                settles_at=parse_iso(terms.get("windowEnd")),
            )

        names = [((s.get("team") or {}).get("name") or s.get("description") or "").strip() for s in sides]
        game_key = games.game_key(rules)
        phrase = games.game_phrase(rules)

        if kind == "SPORTS_MARKET_TYPE_MONEYLINE":
            winner = _WINNER_OF.search(rules)
            if not phrase or not winner or not all(names):
                return []
            # Keeps a period such as "the first half of" that stands before the game.
            scope = rules[winner.end():rules.index(phrase.split(" vs")[0], winner.end())] if phrase.split(" vs")[0] in rules else ""
            return [
                build(side, f"{names[side]} wins {scope}{phrase}", names[side], (names[side], names[1 - side]))
                for side in (LONG, SHORT)
            ]

        if kind == "SPORTS_MARKET_TYPE_SPREAD":
            spread = _SPREAD.match(game_key or "")
            line = d.get("line")
            if not spread or not line or not all(names):
                return []
            # The line belongs to the long side. Only the side giving points is "wins by over X".
            side = LONG if line < 0 else SHORT
            label = f"{names[side]} wins by over {abs(line):g} {spread.group('unit')}s"
            return [build(side, label + game_key[spread.end():], label, (names[side], names[1 - side]))]

        if game_key:
            key = game_key
        elif phrase:
            asked = _QUESTION_DATE.sub("", question).rstrip("? ")
            key = f"{_IN_THE_MATCH.sub('', asked)} in {phrase}"
        elif not title and not terms:
            key = question
        elif terms or title.lower() == question.lower():
            # The question names no condition ("Carnell Tate") or no year ("BTC Price on Dec 30").
            key = games.condition(rules) or question
        else:
            key = f"{question.replace('___', '').replace('  ', ' ')} - {title}"

        # On a game total the long side is "Over", which the key already says.
        label = title if title.lower() not in ("", question.lower()) and not kind.endswith("_TOTAL") else ""
        return [build(LONG, key, label)]
