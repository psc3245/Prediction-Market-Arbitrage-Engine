import argparse
import asyncio
import json
import os
from datetime import datetime

from generate_pairs import MatchResult, match
from util import verdict_cache
from util.log import LogLevel, set_level

REPORT_DIR = "data"


def close_time_delta_days(pair) -> float | None:
    """Days between the two platforms' close times (reporting only)."""
    if not pair.pm_close_time or not pair.k_close_time:
        return None
    try:
        return round(abs((pair.pm_close_time - pair.k_close_time).total_seconds()) / 86400, 2)
    except TypeError:
        return None


def pair_to_dict(pair) -> dict:
    return {
        "kalshi_id": pair.kalshi_id,
        "kalshi_question": pair.kalshi_question,
        "kalshi_yes_means": pair.k_yes_label,
        "polymarket_id": pair.polymarket_id,
        "polymarket_source_id": pair.pm_source_id,
        "polymarket_outcome_index": pair.pm_outcome_index,
        "polymarket_question": pair.polymarket_question,
        "polymarket_yes_means": pair.pm_yes_label,
        "polymarket_outcomes": list(pair.pm_outcomes),
        "same_matchup": pair.same_matchup,
        "close_time_delta_days": close_time_delta_days(pair),
        "stage1_reason": pair.stage1_reason,
        "stage2_reasons": pair.stage2_reasons,
        "stage2_risks": pair.stage2_risks,
    }


def result_to_dict(result: MatchResult) -> dict:
    return {
        "summary": {
            "kalshi_fetched": result.kalshi_fetched,
            "pm_fetched": result.pm_fetched,
            "potential_matches": result.potential_matches,
            "candidate_pairs": result.candidate_pairs,
            "llm_calls": result.llm_calls,
            "llm_outcomes": result.llm_outcomes,
            "reject_reasons": result.reject_reasons,
            "confirmed": len(result.confirmed),
            "kalshi_complete": result.kalshi_complete,
            "pm_complete": result.pm_complete,
            "runtime_seconds": round(result.runtime_seconds, 2),
        },
        "pairs": [pair_to_dict(p) for p in result.confirmed],
    }


def format_report(result: MatchResult) -> str:
    lines = []
    add = lines.append

    evaluated = sum(result.reject_reasons.values())
    accepted = result.reject_reasons.get("accepted", 0)
    rejected = evaluated - accepted
    confirmed = len(result.confirmed)

    add("=" * 80)
    add("MATCHING PIPELINE REPORT")
    add("=" * 80)
    if result.stopped_early:
        add("")
        add("  NOTE: stopped early after reaching --max-matches; the rest of the markets were not examined.")
    if not (result.kalshi_complete and result.pm_complete):
        partial = [n for n, ok in (("kalshi", result.kalshi_complete), ("polymarket", result.pm_complete)) if not ok]
        add("")
        add(f"  WARNING: the {' and '.join(partial)} market list is PARTIAL (fetching stopped early).")
        add("  Matches may have been missed; rerun with --refresh once the network is stable.")
    add("")
    add("FUNNEL")
    add(f"  Markets fetched          kalshi={result.kalshi_fetched:,}  polymarket={result.pm_fetched:,}")
    add(f"  Blocking candidates      {result.potential_matches:,}")
    add(f"  Deterministic checks     {evaluated:,} evaluated -> {rejected:,} rejected, {accepted:,} sent to LLM")
    add(f"  LLM calls                {result.llm_calls:,}")
    if result.cache_hits:
        add(f"  Served from verdict cache  stage 1: {result.cache_hits.get('stage1', 0):,}   stage 2: {result.cache_hits.get('stage2', 0):,}")
    add(f"  Confirmed matches        {confirmed:,}  (kalshi pass={len(result.kalshi_matches):,}, pm pass={len(result.pm_matches):,})")
    add(f"  Runtime                  {result.runtime_seconds:,.1f}s")

    if result.llm_calls:
        add(f"  LLM hit rate             {confirmed / result.llm_calls:.1%} of calls confirmed a match")
    if evaluated:
        add(f"  Filtered before LLM      {rejected / evaluated:.1%} of evaluated pairs")

    add("")
    add("LLM OUTCOMES")
    if result.llm_outcomes:
        for key, count in sorted(result.llm_outcomes.items(), key=lambda kv: -kv[1]):
            add(f"  {key:<24} {count:,}")
    else:
        add("  (no LLM calls)")

    stage2 = {k: v for k, v in result.llm_outcomes.items() if k.startswith("stage2_")}
    if stage2:
        add("")
        add("STAGE 2 (full resolution rules, both orders must agree)")
        for key, count in sorted(stage2.items(), key=lambda kv: -kv[1]):
            add(f"  {key:<24} {count:,}")

    add("")
    add("DETERMINISTIC REJECT REASONS")
    if evaluated:
        for key, count in sorted(result.reject_reasons.items(), key=lambda kv: -kv[1]):
            add(f"  {key:<28} {count:>8,}  {count / evaluated:6.1%}")
    else:
        add("  (nothing evaluated)")

    add("")
    add(f"CONFIRMED PAIRS ({confirmed:,}) - review these by hand")
    for i, pair in enumerate(result.confirmed, start=1):
        delta = close_time_delta_days(pair)
        tags = []
        if pair.same_matchup:
            tags.append("team matchup")
        if delta is not None:
            tags.append(f"close-time delta {delta}d")
        suffix = f"  [{', '.join(tags)}]" if tags else ""
        add(f"{i:>4}. K {pair.kalshi_id}: {pair.kalshi_question}")
        add(f"      P {pair.polymarket_id}: {pair.polymarket_question}{suffix}")
        if pair.stage1_reason:
            add(f"      stage 1: {pair.stage1_reason}")
        for reason in pair.stage2_reasons:
            add(f"      stage 2: {reason}")
        for risk in pair.stage2_risks:
            add(f"      fine print differs: {risk}")

    return "\n".join(lines)


def save_report(result: MatchResult, directory: str = REPORT_DIR) -> str:
    os.makedirs(directory, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    path = os.path.join(directory, f"match_report_{stamp}.json")
    with open(path, "w") as f:
        json.dump(result_to_dict(result), f, indent=2, default=str)
    return path


def open_checkpoint(directory: str = REPORT_DIR):
    """Returns (path, on_confirm). on_confirm appends each confirmed pair to a JSONL file
    immediately, so an interrupted or crashed run keeps everything found so far."""
    os.makedirs(directory, exist_ok=True)
    path = os.path.join(directory, f"confirmed_{datetime.now().strftime('%Y%m%d_%H%M%S')}.jsonl")

    def on_confirm(pair, elapsed_seconds: float) -> None:
        record = pair_to_dict(pair)
        record["confirmed_after_seconds"] = round(elapsed_seconds, 1)
        with open(path, "a") as f:
            f.write(json.dumps(record, default=str) + "\n")

    return path, on_confirm


async def main(log_level: LogLevel, max_matches: int | None = None, verdicts_path: str | None = None) -> None:
    set_level(log_level)

    verdict_cache.use(verdicts_path)
    if verdicts_path:
        print(f"Verdict cache: {verdicts_path} (every LLM answer is saved there and reused on later runs)")

    checkpoint_path, on_confirm = open_checkpoint()
    print(f"Each confirmed pair is saved to {checkpoint_path} as it is found.")

    try:
        result = await match(max_matches=max_matches, on_confirm=on_confirm)
    except KeyboardInterrupt:
        print(f"\nInterrupted. Pairs confirmed so far are in {checkpoint_path}")
        return

    print()
    print(format_report(result))

    path = save_report(result)
    print()
    print(f"JSON report written to {path}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Run the matching pipeline and report how well it did.")
    parser.add_argument(
        "--log",
        choices=[level.name.lower() for level in LogLevel],
        default="low",
        help="log verbosity during the run (default: low)",
    )
    parser.add_argument("--max-matches", type=int, default=None, help="stop once this many pairs are confirmed")
    parser.add_argument("--verdicts", default=verdict_cache.DEFAULT_PATH,
                        help=f"verdict cache file (default {verdict_cache.DEFAULT_PATH})")
    parser.add_argument("--no-verdict-cache", action="store_true", help="ask the LLM everything, ignoring and not writing the cache")
    args = parser.parse_args()

    try:
        asyncio.run(main(LogLevel[args.log.upper()], args.max_matches, None if args.no_verdict_cache else args.verdicts))
    except KeyboardInterrupt:
        pass
