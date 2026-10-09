"""
Run the matching pipeline and look at the actual output.

Modes
  python run_sample.py --dry-run            no Ollama; shows what WOULD be sent to the LLM
  python run_sample.py --max-llm 50         real LLM, but only the first 50 candidate pairs
  python run_sample.py --max-matches 100    real LLM; stop once 100 pairs are confirmed (times the run)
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
from market_collection.common import Market
from main import format_report, open_checkpoint, pair_to_dict, save_report
from util import verdict_cache
from util.log import LogLevel, set_level
from util.match_markets import LLM_Verifier

CACHE_PATH = os.path.join("data", "markets_cache.pkl")
TIMING_PATH = os.path.join("data", "timing.json")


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
        self.stage2_rejected = []  # pairs stage 1 approved and stage 2 rejected
        self.skipped = 0
        self._made = 0
        # Wall-clock time spent in each LLM stage, for run-time projections.
        self.stage1_seconds = 0.0
        self.stage1_calls = 0
        self.stage2_seconds = 0.0
        self.stage2_calls = 0
        self.dry_run_cached = 0  # dry run only: pairs that already have a cached stage-1 verdict

    def llm_check_pair(self, pair):
        # Answers served from the verdict cache cost no model time, so they count
        # neither against --max-llm nor toward the measured speed.
        cached = self.has_cached_stage1(pair)

        if not cached and self.max_calls is not None and self._made >= self.max_calls:
            self.skipped += 1
            return None

        if self.dry_run:
            self.call_outcomes["dry_run"] += 1
            if cached:
                self.dry_run_cached += 1
            else:
                self._made += 1
            verdict = False
        else:
            started = time.perf_counter()
            verdict = super().llm_check_pair(pair)
            if not cached:
                self._made += 1
                self.stage1_seconds += time.perf_counter() - started
                self.stage1_calls += 1

        self.records.append((pair, verdict))
        return verdict

    def verify_with_rules(self, pair):
        hits_before = self.cache_hits["stage2"]
        started = time.perf_counter()
        verdict = super().verify_with_rules(pair)
        if self.cache_hits["stage2"] == hits_before:
            self.stage2_seconds += time.perf_counter() - started
            self.stage2_calls += 1
        if verdict is False:
            # Stage 1 approved it but the rules check said no: kept for review.
            self.stage2_rejected.append(pair)
        return verdict


def save_timing(verifier: InstrumentedVerifier) -> None:
    if verifier.stage1_calls < 5:
        return
    timing = {
        "stage1_seconds_per_pair": verifier.stage1_seconds / verifier.stage1_calls,
        # Share of stage-1 pairs approved, i.e. how many go on to the slower stage 2.
        "stage1_approval_rate": verifier.call_outcomes["match_True"] / verifier.stage1_calls,
    }
    if verifier.stage2_calls:
        timing["stage2_seconds_per_pair"] = verifier.stage2_seconds / verifier.stage2_calls
    os.makedirs(os.path.dirname(TIMING_PATH), exist_ok=True)
    with open(TIMING_PATH, "w") as f:
        json.dump(timing, f)


def format_duration(seconds: float) -> str:
    hours, rest = divmod(int(seconds), 3600)
    return f"{hours}h {rest // 60:02d}m" if hours else f"{rest // 60}m {rest % 60:02d}s"


def print_timing_section(verifier: InstrumentedVerifier, pairs_total: int, confirmed: int) -> None:
    print()
    print("=" * 80)
    print("TIMING")
    print("=" * 80)

    if verifier.dry_run:
        if not os.path.exists(TIMING_PATH):
            print("  No measured speed yet. Run once with --max-llm 20 (or --max-matches N) to measure it,")
            print("  then rerun --dry-run to get a full-run estimate.")
            return
        with open(TIMING_PATH) as f:
            timing = json.load(f)
        per_pair = timing["stage1_seconds_per_pair"]
        stage2 = timing.get("stage2_seconds_per_pair", 0.0)
        approval_rate = timing.get("stage1_approval_rate", 0.0)
        cached = verifier.dry_run_cached
        uncached = pairs_total - cached
        stage1_total = uncached * per_pair
        stage2_total = uncached * approval_rate * stage2
        print(f"  Measured speed: {per_pair:.1f}s per stage-1 pair, {stage2:.1f}s per stage-2 check, "
              f"{approval_rate:.0%} of stage-1 pairs go on to stage 2.")
        print(f"  {pairs_total:,} unique pairs would be asked; {cached:,} already have cached verdicts, "
              f"so {uncached:,} need the model. Estimate for a full run:")
        print(f"    stage 1: {format_duration(stage1_total)}   stage 2: {format_duration(stage2_total)}   "
              f"total: {format_duration(stage1_total + stage2_total)}")
        print("  Real runs can be a little shorter: a market stops being asked once one of its candidates is confirmed.")
        return

    calls = verifier.stage1_calls
    if not calls:
        print("  No LLM calls were made.")
        return

    per_pair = verifier.stage1_seconds / calls
    print(f"  Stage 1: {calls:,} pairs in {format_duration(verifier.stage1_seconds)}  ({per_pair:.1f}s per pair)")
    if verifier.stage2_calls:
        print(f"  Stage 2: {verifier.stage2_calls:,} checks in {format_duration(verifier.stage2_seconds)}  "
              f"({verifier.stage2_seconds / verifier.stage2_calls:.1f}s per check)")
    print(f"  Confirmed: {confirmed:,}  ({confirmed / calls:.1%} of stage-1 pairs)")
    print(f"  Total LLM time: {format_duration(verifier.stage1_seconds + verifier.stage2_seconds)}")
    if verifier.skipped:
        print("  This run was cut short, so run --dry-run for the exact number of pairs and a full-run estimate.")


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

    if verifier.stage2_rejected:
        shown = verifier.stage2_rejected[:40]
        print()
        print(f"STAGE 2 REJECTIONS ({len(verifier.stage2_rejected):,}) - stage 1 approved these, the rules check said no.")
        print(f"Showing {len(shown)}; all are saved to the stage2_rejected file. Look for real matches stage 2 was too strict about:")
        print("-" * 80)
        for pair in shown:
            print_pair(pair)
            for reason in pair.stage2_reasons:
                print(f"      stage 2: {reason}")
            print()

    if unresolved:
        print(f"NO VERDICT ({len(unresolved):,}) - Ollama errors or malformed replies; first 5:")
        print("-" * 80)
        for pair in unresolved[:5]:
            print_pair(pair)


def format_cached_rejections(path: str, limit: int = 1000) -> str:
    """Stage-2 rejections (stage 1 approved, the rules check said no) from a verdict cache file."""
    cache = verdict_cache.VerdictCache(path)
    stage2 = cache.records(stage=2)
    rejected = [r for r in stage2 if r["verdict"] is False]
    approved = len(stage2) - len(rejected)

    lines = [
        "=" * 80,
        f"STAGE 2 REJECTIONS in {path}: {len(rejected):,} rejected, {approved:,} confirmed (of {len(stage2):,} checked)",
        "=" * 80,
    ]
    for record in rejected[:limit]:
        details = record.get("details", {})
        lines.append(f"  K {record['kalshi_id']}: {details.get('kalshi_question', '?')[:140]}")
        lines.append(f"  P {record['polymarket_id']}: {details.get('polymarket_question', '?')[:140]}")
        for reason in record["reasons"]:
            lines.append(f"      reason: {reason}")
        for differences in details.get("differences", []):
            for difference in differences:
                lines.append(f"      difference: {difference}")
        lines.append("")
    if len(rejected) > limit:
        lines.append(f"  ... {len(rejected) - limit:,} more (use --sample N to show more)")
    return "\n".join(lines)


def save_stage2_rejections(verifier: InstrumentedVerifier, directory: str = "data") -> str | None:
    if not verifier.stage2_rejected:
        return None
    os.makedirs(directory, exist_ok=True)
    path = os.path.join(directory, f"stage2_rejected_{time.strftime('%Y%m%d_%H%M%S')}.json")
    with open(path, "w") as f:
        json.dump([pair_to_dict(p) for p in verifier.stage2_rejected], f, indent=2, default=str)
    return path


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

    # Must be switched on before the verifier is created: it picks the cache up at construction.
    verdict_cache.use(None if args.no_verdict_cache else args.verdicts)
    if not args.no_verdict_cache:
        print(f"Verdict cache: {args.verdicts} (answers are saved there and reused on later runs)")

    verifier = InstrumentedVerifier(dry_run=args.dry_run, max_calls=args.max_llm)
    generate_pairs.LLM_Verifier = lambda: verifier

    on_confirm = None
    if not args.dry_run:
        checkpoint_path, on_confirm = open_checkpoint()
        print(f"Each confirmed pair is saved to {checkpoint_path} as it is found.")

    result = await generate_pairs.match(max_matches=args.max_matches, on_confirm=on_confirm)

    print()
    print(format_report(result))
    print_candidate_sections(verifier, args.sample, args.seed)

    # Unique pairs asked about (result.candidate_pairs counts a pair once per pass).
    pairs_total = len(verifier.records)
    print_timing_section(verifier, pairs_total, len(result.confirmed))

    if args.dry_run:
        print("Dry run: nothing was sent to Ollama, so no report file was written.")
    else:
        save_timing(verifier)
        path = save_report(result)
        print()
        print(f"JSON report written to {path}")
        rejected_path = save_stage2_rejections(verifier)
        if rejected_path:
            print(f"Stage-2 rejections (with reasons) written to {rejected_path}")

    if args.compare:
        old = load_report_pairs(args.compare)
        new = pairs_by_key([pair_to_dict(p) for p in result.confirmed])
        print(format_diff(old, new, os.path.basename(args.compare), "this run"))


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--dry-run", action="store_true", help="skip Ollama; show which pairs would be sent to it")
    parser.add_argument("--max-llm", type=int, default=None, help="stop asking the LLM after this many pairs")
    parser.add_argument("--max-matches", type=int, default=None, help="stop once this many pairs are confirmed")
    parser.add_argument("--sample", type=int, default=20, help="how many example pairs to print (default 20)")
    parser.add_argument("--seed", type=int, default=0, help="seed for the example sample (default 0)")
    parser.add_argument("--compare", metavar="REPORT.json", help="diff this run's confirmed pairs against a saved report")
    parser.add_argument("--diff", nargs=2, metavar=("OLD.json", "NEW.json"), help="diff two saved reports and exit (no run)")
    parser.add_argument("--cache", default=CACHE_PATH, help=f"market cache file (default {CACHE_PATH})")
    parser.add_argument("--refresh", action="store_true", help="re-download markets instead of using the cache")
    parser.add_argument("--verdicts", default=verdict_cache.DEFAULT_PATH,
                        help=f"verdict cache file (default {verdict_cache.DEFAULT_PATH})")
    parser.add_argument("--no-verdict-cache", action="store_true", help="ask the LLM everything; do not read or write the verdict cache")
    parser.add_argument("--review-rejections", action="store_true",
                        help="print the stage-2 rejections saved in the verdict cache and exit (no run)")
    parser.add_argument("--log", choices=[level.name.lower() for level in LogLevel], default="low")
    args = parser.parse_args()

    if args.review_rejections:
        print(format_cached_rejections(args.verdicts, limit=args.sample if args.sample != 20 else 1000))
        return

    if args.diff:
        old, new = (load_report_pairs(p) for p in args.diff)
        print(format_diff(old, new, os.path.basename(args.diff[0]), os.path.basename(args.diff[1])))
        return

    try:
        asyncio.run(run(args))
    except KeyboardInterrupt:
        print("\nInterrupted. Pairs confirmed so far were saved to the data/confirmed_*.jsonl file printed at the start.")


if __name__ == "__main__":
    main()
