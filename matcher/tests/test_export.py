"""The file shared with the C# engine."""
import json

from helpers import make_pair
from util.export import write_pairs

LONG = make_pair(kalshi_id="KX-A", k_source_id="KX-A", polymarket_id="slug-a", pm_source_id="slug-a", stage2_risks=["ties"])
SHORT = make_pair(kalshi_id="KX-B", k_source_id="KX-B", polymarket_id="slug-b:1", pm_source_id="slug-b", pm_outcome_index=1)


def read(path):
    return json.loads(path.read_text(encoding="utf-8"))


def test_markets_have_the_fields_the_engine_reads(tmp_path):
    path = tmp_path / "out" / "markets.json"
    write_pairs([LONG, SHORT], str(path))
    data = read(path)

    (market,) = data["Markets"]
    assert (market["Kalshi"], market["Polymarket"]) == ("KX-A", "slug-a")
    assert market["Name"] and market["Risks"] == ["ties"] and market["ClosesAt"] == "2026-12-31T23:59:00Z"
    assert data["Complete"] is True and data["SchemaVersion"] == 1


def test_short_side_pairs_are_kept_apart_and_use_the_bare_slug(tmp_path):
    path = tmp_path / "markets.json"
    write_pairs([LONG, SHORT], str(path))
    (inverted,) = read(path)["InvertedMarkets"]
    assert (inverted["Kalshi"], inverted["Polymarket"]) == ("KX-B", "slug-b")


def test_a_run_without_pairs_keeps_the_previous_file(tmp_path):
    path = tmp_path / "markets.json"
    write_pairs([LONG], str(path), complete=False)
    before = path.read_text()
    assert "not written" in write_pairs([], str(path))
    assert path.read_text() == before and read(path)["Complete"] is False
    assert [p.name for p in tmp_path.iterdir()] == ["markets.json"], "no temporary file is left"
