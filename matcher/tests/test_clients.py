"""Market clients: retrying HTTP, pagination, filtering, parsing and multi-outcome splitting (no network)."""
import asyncio
from datetime import datetime, timedelta, timezone
from urllib.parse import parse_qs, urlparse

import httpx
import pytest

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
    {"close_time": iso(400)},
    {"close_time": iso(-5)},
    {"close_time": None},
    {"title": ""},
    {"rules_primary": "If Each Yes contract pays per points recorded by X, then the market resolves to Yes."},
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
# Polymarket US
# ----------------------------------------------------------------------
GAME = "the BAL Ravens vs CIN Bengals professional football game scheduled for December 31, 2026"
LISTED = " at 8:15PM ET (as of the listing of the event's first instrument). Overtime is included."


def pm_raw(slug="will-y", long=("Yes", None), short=("No", None), **overrides):
    def side(is_long, description, team):
        return {"long": is_long, "description": description, "team": {"name": team} if team else None}

    raw = {
        "id": "1", "slug": slug, "question": "Will Y happen?", "title": "",
        "description": "This market will settle to Yes if Y happens. Outcome sourced from Z.",
        # Listed short side first: the order means nothing, only the `long` flag does.
        "marketSides": [side(False, *short), side(True, *long)],
        "outcomes": '["No","Yes"]', "endDate": iso(30), "status": "MARKET_STATUS_OPEN",
        "active": True, "closed": False, "archived": False, "hidden": False,
        "bestBidQuote": {"value": "0.40"}, "bestAskQuote": {"value": "0.42"},
        "assetPriceTerms": None, "sportsMarketTypeV2": "SPORTS_MARKET_TYPE_FUTURE",
    }
    raw.update(overrides)
    return raw


def moneyline(**overrides):
    return pm_raw(**{**dict(
        slug="aec-nfl-bal-cin", long=("Ravens", "Baltimore Ravens"), short=("Bengals", "Cincinnati Bengals"),
        sportsMarketTypeV2="SPORTS_MARKET_TYPE_MONEYLINE", question="Who will win? January 1, 2027 at 1:15 AM UTC",
        description=f"This market will settle to the winner of {GAME}{LISTED}",
    ), **overrides})


def spread(line):
    return pm_raw(
        slug="asc-nfl-bal-cin", long=(f"{line:+}", "Baltimore Ravens"), short=(f"{-line:+}", "Cincinnati Bengals"),
        sportsMarketTypeV2="SPORTS_MARKET_TYPE_SPREAD", line=line,
        description=f"This market will settle to Yes if BAL Ravens covers a {line:+} point spread in the second half of {GAME}{LISTED}",
    )


def pm_markets(handler):
    client = PMClient(client=make_client(handler))
    return client, run(client.list_all_markets())


def split(raw):
    return PMClient().to_markets(raw)


def offset_of(request):
    return int(parse_qs(urlparse(str(request.url)).query)["offset"][0])


def test_pm_uses_the_us_exchange_and_sends_its_filters():
    seen = []

    def handler(request):
        seen.append(request.url)
        return httpx.Response(200, json={"markets": []})

    pm_markets(handler)
    query = parse_qs(urlparse(str(seen[0])).query)
    assert seen[0].host == "gateway.polymarket.us" and seen[0].path == "/v1/markets"
    assert query["closed"] == ["false"] and query["active"] == ["true"]
    assert "endDateMin" in query and "endDateMax" in query


def test_pm_plain_market_is_identified_by_its_slug():
    (market,) = split(pm_raw("some-slug"))
    assert (market.market_id, market.source_id, market.outcome_index) == ("some-slug", "some-slug", 0)
    assert market.match_key == "Will Y happen?" and market.yes_label == ""
    assert "settle to Yes if Y happens" in market.rules
    assert market.close_time.tzinfo is not None


@pytest.mark.parametrize("overrides", [
    {"closed": True}, {"archived": True}, {"hidden": True}, {"active": False},
    {"status": "MARKET_STATUS_RESOLVED"}, {"bestBidQuote": None}, {"bestAskQuote": None},
    {"endDate": iso(500)}, {"endDate": None}, {"endDate": "garbage"}, {"question": ""},
    {"marketSides": []},
    {"assetPriceTerms": {"marketType": "ASSET_PRICE_MARKET_TYPE_UP_DOWN"}},
])
def test_pm_filters_out_unwanted_markets(overrides):
    _, markets = pm_markets(lambda r: httpx.Response(200, json={"markets": [pm_raw(**overrides)]}))
    assert markets == []


def test_pm_pages_overlap_so_markets_that_shift_are_not_skipped():
    total = [pm_raw(f"m{i}") for i in range(2300)]

    def handler(request):
        offset = offset_of(request)
        # One earlier market closes after the first page: every later one moves up a row.
        rows = total if offset == 0 else total[1:]
        return httpx.Response(200, json={"markets": rows[offset:offset + 500]})

    client, markets = pm_markets(handler)
    assert len(markets) == 2300 and client.complete is True


def test_pm_skips_malformed_markets_and_returns_partial_on_failure(sleeps):
    def handler(request):
        if offset_of(request) == 0:
            return httpx.Response(200, json={"markets": ["garbage"] + [pm_raw(f"m{i}") for i in range(499)]})
        return httpx.Response(500)

    client, markets = pm_markets(handler)
    assert len(markets) == 499
    assert client.complete is False and client.skipped == 1


def test_pm_winner_market_gives_one_proposition_per_team():
    long, short = split(moneyline())
    assert (long.market_id, short.market_id) == ("aec-nfl-bal-cin", "aec-nfl-bal-cin:1")
    assert (long.outcome_index, short.outcome_index) == (0, 1)
    assert long.match_key == f"Baltimore Ravens wins {GAME}"
    assert short.match_key == f"Cincinnati Bengals wins {GAME}"
    assert short.source_id == "aec-nfl-bal-cin", "the engine subscribes to the bare slug"
    assert "Here YES means: Cincinnati Bengals wins" in short.rules


@pytest.mark.parametrize("line, side, team", [(-3.5, 0, "Baltimore Ravens"), (3.5, 1, "Cincinnati Bengals")])
def test_pm_spread_is_the_side_that_gives_points(line, side, team):
    (market,) = split(spread(line))
    assert market.outcome_index == side
    assert market.match_key == f"{team} wins by over 3.5 points in the second half of {GAME}"


def test_pm_key_comes_from_the_rules_when_the_question_is_not_enough():
    (market,) = split(pm_raw(question="Carnell Tate", title="Carnell Tate",
                             description="This market will settle to Yes if Carnell Tate records 10 or more touchdowns in the 2026 season. Etc."))
    assert market.match_key == "Carnell Tate records 10 or more touchdowns in the 2026 season"


def test_pm_option_title_completes_the_question_and_names_yes():
    (market,) = split(pm_raw(question="Salt Lake City Mayoral Election Winner", title="Luz Escamilla"))
    assert market.match_key == "Salt Lake City Mayoral Election Winner - Luz Escamilla"
    assert market.yes_label == "Luz Escamilla"


def test_kalshi_game_title_is_replaced_by_the_rule_that_names_the_game():
    _, (market,) = kalshi_markets(lambda r: httpx.Response(200, json={"markets": [kalshi_raw(
        title="Miami (FL) wins", yes_sub_title="Miami (FL)",
        rules_primary="If Miami (FL) wins the NC St. vs Miami (FL) men's college basketball game originally scheduled "
                      "for Dec 29, 2026, then the market resolves to Yes.",
    )]}))
    assert market.match_key == ("Miami (FL) wins the NC St. vs Miami (FL) men's college basketball game "
                                "originally scheduled for Dec 29, 2026")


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
