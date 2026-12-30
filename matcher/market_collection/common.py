"""Shared plumbing for market clients: the Market model, retrying HTTP, pagination, time window, parsing helpers."""
import asyncio
import json
import random
from abc import ABC, abstractmethod
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import AsyncIterator, Callable

import httpx

from util.log import log, LogLevel

# Only markets closing within this many days are collected (both platforms).
WINDOW_DAYS = 120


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
    # The id the platform trades under, and which side of it this market's YES is:
    # 0 = buying it (long), 1 = selling it (short; market_id is then "<source_id>:1").
    source_id: str = ""
    outcome_index: int = 0
    # Exact instant a price market is measured, when the platform states one.
    settles_at: datetime | None = None


class FetchError(Exception):
    """A request could not be completed even after retrying."""


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def window(now: datetime | None = None) -> tuple[datetime, datetime]:
    now = now or utc_now()
    return now, now + timedelta(days=WINDOW_DAYS)


def parse_iso(value) -> datetime | None:
    """ISO-8601 string -> aware datetime (naive values are taken as UTC), else None."""
    if not value or not isinstance(value, str):
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)


def to_float(value, default: float = 0.0) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def _retry_after_seconds(response: httpx.Response) -> float | None:
    raw = response.headers.get("Retry-After")
    try:
        return max(0.0, float(raw)) if raw is not None else None
    except ValueError:
        return None


async def get_json(
    client: httpx.AsyncClient,
    url: str,
    *,
    label: str,
    max_attempts: int = 6,
    base_delay: float = 1.0,
    max_delay: float = 30.0,
) -> dict:
    """GET `url` and return the decoded JSON object.

    Retries timeouts, connection errors, 429, 5xx and bodies that are not valid
    JSON, with exponential backoff (honouring Retry-After). Other 4xx responses
    are not retried. Raises FetchError when every attempt failed.
    """
    last_problem = "no attempt made"

    for attempt in range(1, max_attempts + 1):
        delay = min(max_delay, base_delay * 2 ** (attempt - 1)) + random.uniform(0, 0.25)

        try:
            response = await client.get(url)
        except (httpx.TimeoutException, httpx.TransportError) as e:
            last_problem = f"{type(e).__name__}: {e}"
        else:
            status = response.status_code

            if status == 429 or status >= 500:
                last_problem = f"HTTP {status}"
                delay = _retry_after_seconds(response) or delay
                log(LogLevel.HIGH, f"[{label}] HTTP {status}, retry {attempt}/{max_attempts} in {delay:.1f}s")
            elif status >= 400:
                raise FetchError(f"{label}: HTTP {status} (not retryable)")
            else:
                try:
                    data = response.json()
                except (ValueError, json.JSONDecodeError):
                    last_problem = "response was not valid JSON"
                else:
                    if isinstance(data, dict):
                        return data
                    raise FetchError(f"{label}: expected a JSON object, got {type(data).__name__}")

        if attempt < max_attempts:
            log(LogLevel.HIGH, f"[{label}] {last_problem}; attempt {attempt}/{max_attempts}, sleeping {delay:.1f}s")
            await asyncio.sleep(delay)

    raise FetchError(f"{label}: gave up after {max_attempts} attempts ({last_problem})")


async def iter_pages(
    client: httpx.AsyncClient,
    make_url: Callable[[str | None], str],
    get_cursor: Callable[[dict], str | None],
    *,
    label: str,
    status: dict,
    max_pages: int = 100_000,
) -> AsyncIterator[dict]:
    """Yield each page of a cursor-paginated endpoint.

    Never raises for network trouble: on a page that cannot be fetched, or a
    cursor loop, it stops early and sets status["complete"] = False so the
    caller can keep the markets collected so far and say the list is partial.
    """
    cursor = None
    seen_cursors = set()

    for page in range(1, max_pages + 1):
        try:
            data = await get_json(client, make_url(cursor), label=f"{label} page {page}")
        except FetchError as e:
            log(LogLevel.LOW, f"[{label}] WARNING: {e}; stopping with partial results")
            status["complete"] = False
            return

        yield data

        cursor = get_cursor(data)
        if not cursor:
            return

        if cursor in seen_cursors:
            log(LogLevel.LOW, f"[{label}] WARNING: cursor {cursor!r} repeated on page {page}; stopping with partial results")
            status["complete"] = False
            return
        seen_cursors.add(cursor)

    log(LogLevel.LOW, f"[{label}] WARNING: stopped after {max_pages} pages")
    status["complete"] = False
