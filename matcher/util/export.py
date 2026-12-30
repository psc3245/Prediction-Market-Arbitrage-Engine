"""The file the C# engine reads.

"Markets" has the same shape as the engine's markets.json: Name, Kalshi (ticker) and
Polymarket (US slug), plus extra fields it may ignore. In every entry, buying the
Polymarket instrument is the same bet as buying Kalshi YES.

Pairs where Kalshi YES equals SELLING the instrument go to "InvertedMarkets", so that a
reader of "Markets" can never compare such a book the wrong way round.
"""
import json
import os
from datetime import datetime, timezone

from util import games

DEFAULT_PATH = os.path.join("data", "markets.json")
SCHEMA_VERSION = 1


def _utc(value: datetime) -> str:
    return value.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def pair_record(pair) -> dict:
    closes = [t for t in (pair.k_close_time, pair.pm_close_time) if t]
    return {
        "Name": games.short_name(pair.kalshi_question),
        "Kalshi": pair.k_source_id or pair.kalshi_id,
        "Polymarket": pair.pm_source_id or pair.polymarket_id,
        "KalshiTitle": pair.kalshi_question,
        "PolymarketTitle": pair.polymarket_question,
        "ClosesAt": _utc(min(closes)) if closes else None,
        "ConfirmedBy": "rule" if pair.rule_reason else "model",
        "Risks": list(pair.stage2_risks),
    }


def build_document(pairs, complete: bool) -> dict:
    return {
        "SchemaVersion": SCHEMA_VERSION,
        "GeneratedAt": _utc(datetime.now(timezone.utc)),
        "Complete": complete,
        "Markets": [pair_record(p) for p in pairs if p.pm_outcome_index == 0],
        "InvertedMarkets": [pair_record(p) for p in pairs if p.pm_outcome_index != 0],
    }


def write_pairs(pairs, path: str = DEFAULT_PATH, complete: bool = True) -> str:
    """Replace the file in one step, so a reader never sees half of it. Returns a line to print.

    With no pairs an existing file is kept: that is what a failed run (Ollama down) looks like.
    """
    if not pairs:
        return f"No confirmed pairs, so {path} was not written."

    document = build_document(pairs, complete)
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    temporary = f"{path}.tmp"
    with open(temporary, "w", encoding="utf-8") as f:
        json.dump(document, f, indent=2, ensure_ascii=False)
        f.write("\n")
    os.replace(temporary, path)
    return (f"{len(document['Markets']):,} pairs and {len(document['InvertedMarkets']):,} inverted pairs "
            f"written to {path}" + ("" if complete else " (partial run)"))
