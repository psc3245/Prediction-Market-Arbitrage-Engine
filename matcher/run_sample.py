"""
Run the matching pipeline and look at the actual output.

Modes
  python run_sample.py --dry-run            no Ollama; shows what WOULD be sent to the LLM
  python run_sample.py --max-llm 50         real LLM, but only the first 50 candidate pairs
  python run_sample.py                      full run (every candidate pair goes to the LLM)

Comparing runs (the old "match vs match_batch" idea, for any two versions of the code)
  python run_sample.py --compare data/match_report_X.json    run, then diff against a saved report
  python run_sample.py --diff OLD.json NEW.json              diff two saved reports, no run

Downloaded markets are cached in data/markets_cache.pkl so reruns skip the slow
fetch (use --refresh to download again).
"""
import argparse
import asyncio
import json
import os
import pickle
import random
import time
from collections import Counter
from dataclasses import fields

import generate_pairs
from models import Market
from main import format_report, pair_to_dict, save_report
from util.log import LogLevel, set_level
from util.match_markets import LLM_Verifier

CACHE_PATH = os.path.join("data", "markets_cache.pkl")


# ----------------------------------------------------------------------
# Market cache
# ----------------------------------------------------------------------
def install_market_cache(path: str, refresh: bool) -> None:
    # The cache is only valid for the Market layout it was written with.
    layout = [f.name for f in fields(Market)]
    cache = {}

    if not refresh and os.path.exists(path):
        with open(path, "rb") as f:
            loaded = pickle.load(f)
        if loaded.get("_layout") == layout:
            cache = loaded
            age_minutes = (time.time() - os.path.getmtime(path)) / 60
            print(f"[cache] using {path} (downloaded {age_minutes:.0f} min ago; --refresh to re-download)")
        else:
            print(f"[cache] {path} was written for an older Market layout; re-downloading")

    real_clients = {"kalshi": generate_pairs.KalshiClient, "pm": generate_pairs.PMClient}

    def cached_client(name):
        class CachedClient:
            complete = True

            async def list_all_markets(self):
                if name not in cache:
                    real = real_clients[name]()
                    markets = await real.list_all_markets()
                    self.complete = getattr(real, "complete", True)
                    if not self.complete:
                        # Never cache a partial list: the next run should try again.
                        return markets
                    cache[name] = markets
                    cache["_layout"] = layout
                    os.makedirs(os.path.dirname(path), exist_ok=True)
                    with open(path, "wb") as f:
                        pickle.dump(cache, f)
                return cache[name]

        return CachedClient

    generate_pairs.KalshiClient = cached_client("kalshi")
    generate_pairs.PMClient = cached_client("pm")


# ----------------------------------------------------------------------
# Verifier that records what it was asked
# ----------------------------------------------------------------------
class InstrumentedVerifier(LLM_Verifier):
    def __init__(self, dry_run: bool = False, max_calls: int | None = None):
        super().__init__()
        self.dry_run = dry_run
        self.max_calls = max_calls
        self.records = []  # (pair, verdict)
        self.skipped = 0
        self._made = 0

    def llm_check_pair(self, pair):
        if self.max_calls is not None and self._made >= self.max_calls:
            self.skipped += 1
            return None

        self._made += 1

        if self.dry_run:
            self.call_outcomes["dry_run"] += 1
            verdict = False
        else:
            verdict = super().llm_check_pair(pair)

        self.records.append((pair, verdict))
        return verdict


# ----------------------------------------------------------------------
# Output sections
# ----------------------------------------------------------------------
def print_pair(pair, tag: str = "") -> None:
    suffix = f"   [{tag}]" if tag else ""
    print(f"  K {pair.kalshi_id}: {pair.kalshi_question[:140]}")
    print(f"  P {pair.polymarket_id}: {pair.polymarket_question[:140]}{suffix}")
    print()


def print_candidate_sections(verifier: InstrumentedVerifier, sample: int, seed: int) -> None:
    pairs = [pair for pair, _ in verifier.records]
    rng = random.Random(seed)

    print()
    print("=" * 80)
    print("WHAT REACHED THE LLM")
    print("=" * 80)
    print(f"  pairs asked about: {len(pairs):,}" + (f"   (skipped by --max-llm: {verifier.skipped:,})" if verifier.skipped else ""))

    by_kalshi = Counter(p.kalshi_id for p in pairs)
    if by_kalshi:
        print()
        print("  Kalshi markets with the most candidates (large numbers usually mean a too-loose filter):")
        for kalshi_id, count in by_kalshi.most_common(8):
            question = next(p.kalshi_question for p in pairs if p.kalshi_id == kalshi_id)
            print(f"    {count:>5}  {kalshi_id}  {question[:80]}")

    if verifier.dry_run:
        print()
        print(f"RANDOM SAMPLE OF {min(sample, len(pairs))} CANDIDATE PAIRS (the LLM would be asked these)")
        print("-" * 80)
        for pair in rng.sample(pairs, min(sample, len(pairs))):
            print_pair(pair, "same team matchup" if pair.same_matchup else "")
        return

    rejected = [p for p, verdict in verifier.records if verdict is False]
    unresolved = [p for p, verdict in verifier.records if verdict is None]

    print()
    print(f"RANDOM SAMPLE OF LLM-REJECTED PAIRS ({min(sample, len(rejected))} of {len(rejected):,}) - look for real matches the LLM missed")
    print("-" * 80)
    for pair in rng.sample(rejected, min(sample, len(rejected))):
        print_pair(pair)

    if unresolved:
        print(f"NO VERDICT ({len(unresolved):,}) - Ollama errors or malformed replies; first 5:")
        print("-" * 80)
        for pair in unresolved[:5]:
            print_pair(pair)


# ----------------------------------------------------------------------
# Comparing two sets of confirmed pairs
# ----------------------------------------------------------------------
def pairs_by_key(pairs: list[dict]) -> dict:
    return {(p["kalshi_id"], p["polymarket_id"]): p for p in pairs}


def format_diff(old: dict, new: dict, old_name: str, new_name: str, limit: int = 15) -> str:
    only_old = sorted(set(old) - set(new))
    only_new = sorted(set(new) - set(old))
    both = set(old) & set(new)

    lines = ["", "=" * 80, f"COMPARISON: {old_name}  vs  {new_name}", "=" * 80]
    lines.append(f"  {'':28}{'count':>8}")
    lines.append(f"  {'in both':<28}{len(both):>8,}")
    lines.append(f"  {'only in ' + old_name:<28}{len(only_old):>8,}")
    lines.append(f"  {'only in ' + new_name:<28}{len(only_new):>8,}")

    def section(title, keys, source):
        if not keys:
            return
        lines.append("")
        lines.append(f"{title} (showing {min(limit, len(keys))} of {len(keys):,})")
        for key in keys[:limit]:
            p = source[key]
            lines.append(f"  K {p['kalshi_id']}: {p['kalshi_question'][:110]}")
            lines.append(f"  P {p['polymarket_id']}: {p['polymarket_question'][:110]}")
            lines.append("")

    section(f"ONLY IN {old_name.upper()} (lost? check these)", only_old, old)
    section(f"ONLY IN {new_name.upper()} (new? check these for false positives)", only_new, new)
    return "\n".join(lines)


def load_report_pairs(path: str) -> dict:
    with open(path) as f:
        return pairs_by_key(json.load(f)["pairs"])


# ----------------------------------------------------------------------
# Main
# ----------------------------------------------------------------------
async def run(args) -> None:
    set_level(LogLevel[args.log.upper()])
    install_market_cache(args.cache, args.refresh)

    verifier = InstrumentedVerifier(dry_run=args.dry_run, max_calls=args.max_llm)
    generate_pairs.LLM_Verifier = lambda: verifier

    result = await generate_pairs.match()

    print()
    print(format_report(result))
    print_candidate_sections(verifier, args.sample, args.seed)

    if args.dry_run:
        print("Dry run: nothing was sent to Ollama, so no report file was written.")
    else:
        path = save_report(result)
        print()
        print(f"JSON report written to {path}")

    if args.compare:
        old = load_report_pairs(args.compare)
        new = pairs_by_key([pair_to_dict(p) for p in result.confirmed])
        print(format_diff(old, new, os.path.basename(args.compare), "this run"))


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--dry-run", action="store_true", help="skip Ollama; show which pairs would be sent to it")
    parser.add_argument("--max-llm", type=int, default=None, help="stop asking the LLM after this many pairs")
    parser.add_argument("--sample", type=int, default=20, help="how many example pairs to print (default 20)")
    parser.add_argument("--seed", type=int, default=0, help="seed for the example sample (default 0)")
    parser.add_argument("--compare", metavar="REPORT.json", help="diff this run's confirmed pairs against a saved report")
    parser.add_argument("--diff", nargs=2, metavar=("OLD.json", "NEW.json"), help="diff two saved reports and exit (no run)")
    parser.add_argument("--cache", default=CACHE_PATH, help=f"market cache file (default {CACHE_PATH})")
    parser.add_argument("--refresh", action="store_true", help="re-download markets instead of using the cache")
    parser.add_argument("--log", choices=[level.name.lower() for level in LogLevel], default="low")
    args = parser.parse_args()

    if args.diff:
        old, new = (load_report_pairs(p) for p in args.diff)
        print(format_diff(old, new, os.path.basename(args.diff[0]), os.path.basename(args.diff[1])))
        return

    asyncio.run(run(args))


if __name__ == "__main__":
    main()
