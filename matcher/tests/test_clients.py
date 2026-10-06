"""Market clients: retrying HTTP, pagination, filtering and parsing (no network)."""
import asyncio
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import httpx
import pytest

ROOT_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT_DIR))

from market_collection import common
from market_collection.common import FetchError, get_json, iter_pages
from market_collection.kalshi_client import KalshiClient
from market_collection.pm_client import PMClient


def iso(days_from_now: float) -> str:
    return (datetime.now(timezone.utc) + timedelta(days=days_from_now)).strftime("%Y-%m-%dT%H:%M:%SZ")


@pytest.fixture
def sleeps(monkeypatch):
    recorded = []

    async def fake_sleep(seconds):
        recorded.append(seconds)

    monkeypatch.setattr(common.asyncio, "sleep", fake_sleep)
    return recorded


def make_client(handler):
    return httpx.AsyncClient(transport=httpx.MockTransport(handler))


def run(coro):
    return asyncio.run(coro)


# ----------------------------------------------------------------------
# get_json
# ----------------------------------------------------------------------
def test_get_json_returns_object():
    async def go():
        async with make_client(lambda request: httpx.Response(200, json={"a": 1})) as client:
            return await get_json(client, "https://x/y", label="t")

    assert run(go()) == {"a": 1}


def test_get_json_retries_timeouts_then_succeeds(sleeps):
    calls = []

    def handler(request):
        calls.append(1)
        if len(calls) < 3:
            raise httpx.ReadTimeout("slow")
        return httpx.Response(200, json={"ok": True})

    async def go():
        async with make_client(handler) as client:
            return await get_json(client, "https://x/y", label="t")

    assert run(go()) == {"ok": True}
    assert len(calls) == 3
    assert len(sleeps) == 2


@pytest.mark.parametrize("status", [429, 500, 502, 503])
def test_get_json_retries_rate_limits_and_server_errors(sleeps, status):
    calls = []

    def handler(request):
        calls.append(1)
        return httpx.Response(status) if len(calls) == 1 else httpx.Response(200, json={"ok": 1})

    async def go():
        async with make_client(handler) as client:
            return await get_json(client, "https://x/y", label="t")

    assert run(go()) == {"ok": 1}
    assert len(calls) == 2


def test_get_json_honours_retry_after(sleeps):
    calls = []

    def handler(request):
        calls.append(1)
        if len(calls) == 1:
            return httpx.Response(429, headers={"Retry-After": "7"})
        return httpx.Response(200, json={})

    async def go():
        async with make_client(handler) as client:
            await get_json(client, "https://x/y", label="t")

    run(go())
    assert sleeps == [7.0]


def test_get_json_does_not_retry_client_errors(sleeps):
    calls = []

    def handler(request):
        calls.append(1)
        return httpx.Response(404)

    async def go():
        async with make_client(handler) as client:
            await get_json(client, "https://x/y", label="t")

    with pytest.raises(FetchError, match="404"):
        run(go())
    assert len(calls) == 1


def test_get_json_retries_invalid_json_then_gives_up(sleeps):
    async def go():
        async with make_client(lambda request: httpx.Response(200, text="<html>oops")) as client:
            await get_json(client, "https://x/y", label="t", max_attempts=3)

    with pytest.raises(FetchError, match="gave up after 3 attempts"):
        run(go())
    assert len(sleeps) == 2


def test_get_json_rejects_non_object_bodies():
    async def go():
        async with make_client(lambda request: httpx.Response(200, json=[1, 2])) as client:
            await get_json(client, "https://x/y", label="t")

    with pytest.raises(FetchError, match="expected a JSON object"):
        run(go())


# ----------------------------------------------------------------------
# iter_pages
# ----------------------------------------------------------------------
def collect_pages(handler, **kwargs):
    status = {"complete": True}

    async def go():
        pages = []
        async with make_client(handler) as client:
            async for data in iter_pages(
                client,
                lambda cursor: f"https://x/list?cursor={cursor or ''}",
                lambda data: data.get("next"),
                label="t",
                status=status,
                **kwargs,
            ):
                pages.append(data)
        return pages

    return run(go()), status


def test_iter_pages_follows_cursors_to_the_end():
    def handler(request):
        cursor = parse_qs(urlparse(str(request.url)).query).get("cursor", [""])[0]
        nxt = {"": "a", "a": "b", "b": None}[cursor]
        return httpx.Response(200, json={"items": [cursor], "next": nxt})

    pages, status = collect_pages(handler)
    assert [p["items"][0] for p in pages] == ["", "a", "b"]
    assert status["complete"] is True


def test_iter_pages_stops_on_repeated_cursor_and_marks_partial():
    pages, status = collect_pages(lambda request: httpx.Response(200, json={"next": "same"}))
    assert len(pages) == 2
    assert status["complete"] is False


def test_iter_pages_keeps_earlier_pages_when_a_later_page_fails(sleeps):
    def handler(request):
        cursor = parse_qs(urlparse(str(request.url)).query).get("cursor", [""])[0]
        if cursor == "":
            return httpx.Response(200, json={"items": [1], "next": "a"})
        return httpx.Response(500)

    pages, status = collect_pages(handler)
    assert len(pages) == 1
    assert status["complete"] is False


# ----------------------------------------------------------------------
# Kalshi
# ----------------------------------------------------------------------
def kalshi_raw(ticker="KX-1", **overrides):
    raw = {
        "ticker": ticker, "title": "Will X happen?", "yes_sub_title": "",
        "rules_primary": "Resolves Yes if X happens.", "rules_secondary": "Per the official source.",
        "volume_24h_fp": "50.0", "close_time": iso(30),
    }
    raw.update(overrides)
    return raw


def kalshi_markets(handler):
    client = KalshiClient(client=make_client(handler))
    markets = run(client.list_all_markets())
    return client, markets


def test_kalshi_parses_rules_labels_and_close_time():
    client, markets = kalshi_markets(lambda r: httpx.Response(200, json={"markets": [
        kalshi_raw(yes_sub_title="Lakers"),
    ]}))
    market = markets[0]

    assert market.market_id == "KX-1"
    assert market.match_key == "Will X happen? - Lakers"
    assert market.yes_label == "Lakers"
    assert market.outcomes == ("Yes", "No")
    assert "Resolves Yes if X happens." in market.rules and "official source" in market.rules
    assert market.close_time.tzinfo is not None
    assert client.complete is True


@pytest.mark.parametrize("overrides", [
    {"mve_collection_ticker": "MVE-1"},
    {"primary_participant_key": "p"},
    {"volume_24h_fp": "0"},
    {"volume_24h_fp": None},
    {"close_time": iso(400)},
    {"close_time": iso(-5)},
    {"close_time": None},
    {"title": ""},
    {"ticker": None},
])
def test_kalshi_filters_out_unwanted_markets(overrides):
    _, markets = kalshi_markets(lambda r: httpx.Response(200, json={"markets": [kalshi_raw(**overrides)]}))
    assert markets == []


def test_kalshi_skips_malformed_markets_without_crashing():
    client, markets = kalshi_markets(lambda r: httpx.Response(200, json={"markets": [
        "not a dict", kalshi_raw("KX-GOOD"), {"ticker": "KX-BAD", "title": "t", "volume_24h_fp": "5", "close_time": 12345},
    ]}))
    assert [m.market_id for m in markets] == ["KX-GOOD"]
    assert client.skipped >= 1


def test_kalshi_paginates_and_dedupes_by_ticker():
    def handler(request):
        cursor = parse_qs(urlparse(str(request.url)).query).get("cursor", [""])[0]
        if cursor == "":
            return httpx.Response(200, json={"markets": [kalshi_raw("A"), kalshi_raw("B")], "cursor": "c2"})
        return httpx.Response(200, json={"markets": [kalshi_raw("B"), kalshi_raw("C")], "cursor": ""})

    client, markets = kalshi_markets(handler)
    assert sorted(m.market_id for m in markets) == ["A", "B", "C"]
    assert client.complete is True


def test_kalshi_returns_partial_results_when_a_page_keeps_failing(sleeps):
    def handler(request):
        cursor = parse_qs(urlparse(str(request.url)).query).get("cursor", [""])[0]
        if cursor == "":
            return httpx.Response(200, json={"markets": [kalshi_raw("A")], "cursor": "c2"})
        return httpx.Response(503)

    client, markets = kalshi_markets(handler)
    assert [m.market_id for m in markets] == ["A"]
    assert client.complete is False


def test_kalshi_request_carries_the_close_window():
    seen = []

    def handler(request):
        seen.append(parse_qs(urlparse(str(request.url)).query))
        return httpx.Response(200, json={"markets": []})

    kalshi_markets(handler)
    query = seen[0]
    assert query["status"] == ["open"] and query["mve_filter"] == ["exclude"]
    span = int(query["max_close_ts"][0]) - int(query["min_close_ts"][0])
    assert span == common.WINDOW_DAYS * 86400


# ----------------------------------------------------------------------
# Polymarket
# ----------------------------------------------------------------------
def pm_raw(market_id=101, **overrides):
    raw = {
        "id": market_id, "question": "Will Y happen?", "outcomes": '["Yes", "No"]',
        "description": "Resolves Yes if Y happens.", "resolutionSource": "",
        "volume24hr": 500.0, "liquidityNum": 9000.0, "endDate": iso(30),
        "active": True, "closed": False, "archived": False, "acceptingOrders": True,
        "groupItemTitle": "",
    }
    raw.update(overrides)
    return raw


def pm_markets(handler):
    client = PMClient(client=make_client(handler))
    markets = run(client.list_all_markets())
    return client, markets


def test_pm_parses_rules_outcomes_and_ids():
    _, markets = pm_markets(lambda r: httpx.Response(200, json={"markets": [
        pm_raw(resolutionSource="https://source.example"),
    ]}))
    market = markets[0]

    assert market.market_id == "101"
    assert market.outcomes == ("Yes", "No")
    assert market.yes_label == "", "plain Yes/No markets need no YES label"
    assert "Resolves Yes if Y happens." in market.rules and "https://source.example" in market.rules
    assert market.close_time.tzinfo is not None


@pytest.mark.parametrize("raw, expected", [
    ('["Yes", "No"]', ("Yes", "No")),
    (["Over", "Under"], ("Over", "Under")),
    ("not json", ()),
    (None, ()),
    ('{"a": 1}', ()),
])
def test_pm_outcome_parsing(raw, expected):
    assert PMClient.parse_outcomes(raw) == expected


@pytest.mark.parametrize("overrides", [
    {"closed": True},
    {"archived": True},
    {"active": False},
    {"acceptingOrders": False},
    {"volume24hr": 3},
    {"volume24hr": None},
    {"liquidityNum": 100},
    {"liquidityNum": None, "liquidity": "100"},
    {"endDate": iso(500)},
    {"endDate": iso(-2)},
    {"endDate": None},
    {"endDate": "garbage"},
    {"question": ""},
    {"id": None},
])
def test_pm_filters_out_unwanted_markets(overrides):
    _, markets = pm_markets(lambda r: httpx.Response(200, json={"markets": [pm_raw(**overrides)]}))
    assert markets == []


def test_pm_liquidity_falls_back_to_the_string_field():
    _, markets = pm_markets(lambda r: httpx.Response(200, json={"markets": [
        pm_raw(liquidityNum=None, liquidity="2500.5"),
    ]}))
    assert len(markets) == 1


def test_pm_has_no_market_count_cap_and_follows_every_page():
    def handler(request):
        cursor = parse_qs(urlparse(str(request.url)).query).get("after_cursor", ["0"])[0]
        page = int(cursor)
        markets = [pm_raw(page * 100 + i) for i in range(100)]
        return httpx.Response(200, json={"markets": markets, "next_cursor": str(page + 1) if page < 59 else None})

    client, markets = pm_markets(handler)
    assert len(markets) == 6000, "the old 5,000 cap is gone"
    assert client.complete is True


def test_pm_sends_server_side_filters():
    seen = []

    def handler(request):
        seen.append(parse_qs(urlparse(str(request.url)).query))
        return httpx.Response(200, json={"markets": []})

    pm_markets(handler)
    query = seen[0]
    assert query["closed"] == ["false"]
    assert query["liquidity_num_min"] == ["500"]
    assert "end_date_min" in query and "end_date_max" in query


def test_pm_skips_malformed_markets_and_returns_partial_on_failure(sleeps):
    def handler(request):
        cursor = parse_qs(urlparse(str(request.url)).query).get("after_cursor", [""])[0]
        if cursor == "":
            return httpx.Response(200, json={"markets": [pm_raw(1), "garbage", pm_raw(2)], "next_cursor": "n"})
        return httpx.Response(500)

    client, markets = pm_markets(handler)
    assert sorted(m.market_id for m in markets) == ["1", "2"]
    assert client.complete is False
    assert client.skipped == 1


def test_clients_close_their_own_http_client(monkeypatch):
    closed = []
    real_aclose = httpx.AsyncClient.aclose

    async def tracking_aclose(self):
        closed.append(1)
        await real_aclose(self)

    monkeypatch.setattr(httpx.AsyncClient, "aclose", tracking_aclose)

    async def fake_get(self, url, **kwargs):
        return httpx.Response(200, json={"markets": []}, request=httpx.Request("GET", url))

    monkeypatch.setattr(httpx.AsyncClient, "get", fake_get)

    run(PMClient().list_all_markets())
    run(KalshiClient().list_all_markets())
    assert len(closed) == 2
