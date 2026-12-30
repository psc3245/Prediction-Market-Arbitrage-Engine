from dataclasses import dataclass, field
from typing import Callable
import time
import spacy
from util.match_markets import CandidatePair, CandidatePairGenerator, LLM_Verifier
from util.market_processor import MarketPreprocessor, LookupTable
from util.log import log, LogLevel
from market_collection.kalshi_client import KalshiClient
from market_collection.pm_client import PMClient

PROGRESS_SECONDS = 60


@dataclass
class MatchResult:
    kalshi_matches: list[CandidatePair] = field(default_factory=list)
    pm_matches: list[CandidatePair] = field(default_factory=list)
    kalshi_fetched: int = 0
    pm_fetched: int = 0
    potential_matches: int = 0
    candidate_pairs: int = 0
    llm_outcomes: dict = field(default_factory=dict)
    reject_reasons: dict = field(default_factory=dict)
    runtime_seconds: float = 0.0
    # False when a platform's market list is partial (network trouble while fetching).
    kalshi_complete: bool = True
    pm_complete: bool = True
    # True when the run stopped because it reached max_matches.
    stopped_early: bool = False
    # Verdicts served from the persistent verdict cache instead of Ollama.
    cache_hits: dict = field(default_factory=dict)

    @property
    def confirmed(self) -> list[CandidatePair]:
        return self.kalshi_matches + self.pm_matches

    @property
    def confirmed_by_rule(self) -> int:
        return sum(1 for pair in self.confirmed if pair.rule_reason)

    @property
    def llm_calls(self) -> int:
        return sum(self.llm_outcomes.values())


@dataclass
class _RunState:
    """Shared across the two passes: timing, the match limit and the checkpoint hook."""
    started: float
    max_matches: int | None = None
    on_confirm: Callable | None = None
    confirmed_total: int = 0
    last_progress: float = 0.0

    @property
    def limit_reached(self) -> bool:
        return self.max_matches is not None and self.confirmed_total >= self.max_matches

    def elapsed(self) -> float:
        return time.perf_counter() - self.started


def _clock(seconds: float) -> str:
    seconds = int(seconds)
    return f"{seconds // 3600}h{seconds % 3600 // 60:02d}m{seconds % 60:02d}s"


def _run_pass(label, sources, lookup_table, generator, verifier,
              source_matched, candidate_matched, evaluate, rejected_pairs, run):
    """Match each source market against the opposite platform.

    `evaluate(source, candidate)` returns a CandidatePair or None.
    `rejected_pairs` holds (kalshi_id, pm_id) the LLM already said no to, shared
    across passes so the same pair is never sent to the LLM twice.
    Returns (confirmed pairs, potential matches seen, candidate pairs sent on).
    """
    confirmed = []
    potential_total = 0
    candidate_total = 0
    processed = 0

    total_sources = len(sources)

    for source in sources:
        if run.limit_reached:
            break

        source_id = source.market.market_id

        if source_id in source_matched:
            continue

        rows = lookup_table.sorted_lookup_by_market(source)
        potential_total += len(rows)

        pairs = []
        for row in rows:
            candidate = row.market
            candidate_id = candidate.market.market_id
            if candidate_id in candidate_matched:
                continue
            pair = evaluate(source, candidate)
            if pair:
                pairs.append((pair, candidate_id))
        candidate_total += len(pairs)

        for pair, candidate_id in pairs:
            pair_key = (pair.kalshi_id, pair.polymarket_id)
            if pair_key in rejected_pairs:
                continue

            verdict = True if pair.rule_reason else verifier.llm_check_pair(pair)

            if verdict is True:
                pair.stage1_reason = pair.rule_reason or getattr(verifier, "last_reason", None)

                # Second, stricter check with the full resolution rules.
                verify_with_rules = getattr(verifier, "verify_with_rules", None)
                if verify_with_rules is not None and not pair.rule_reason:
                    stage2 = verify_with_rules(pair)
                    if stage2 is not True:
                        if stage2 is False:
                            rejected_pairs.add(pair_key)
                        continue

                confirmed.append(pair)
                source_matched.add(source_id)
                candidate_matched.add(candidate_id)
                run.confirmed_total += 1

                log(
                    LogLevel.LOW,
                    f"[match] CONFIRMED #{run.confirmed_total} after {_clock(run.elapsed())}\n"
                    f"    K {pair.kalshi_id}: {pair.kalshi_question[:120]}\n"
                    f"    P {pair.polymarket_id}: {pair.polymarket_question[:120]}",
                )
                if run.on_confirm:
                    run.on_confirm(pair, run.elapsed())
                break

            if verdict is False:
                rejected_pairs.add(pair_key)

        processed += 1

        if rows:
            log(
                LogLevel.HIGH,
                f"[match] {label} it={processed} id={source_id} "
                f"potential_matches={len(rows)} candidate_pairs={len(pairs)}",
            )

        now = time.perf_counter()
        if now - run.last_progress >= PROGRESS_SECONDS:
            run.last_progress = now
            llm_calls = sum(verifier.call_outcomes.values())
            minutes = max(run.elapsed() / 60, 1e-9)
            log(
                LogLevel.LOW,
                f"[match] {_clock(run.elapsed())} | {label} {processed:,}/{total_sources:,} markets | "
                f"candidates={candidate_total:,} | LLM calls={llm_calls:,} ({llm_calls / minutes:.1f}/min) | "
                f"confirmed={run.confirmed_total}"
                + (f"/{run.max_matches}" if run.max_matches else ""),
            )

    log(
        LogLevel.LOW,
        f"[match] {label.upper()} PASS DONE | markets={processed} "
        f"potential={potential_total} candidates={candidate_total} "
        f"confirmed={len(confirmed)}",
    )
    log(LogLevel.LOW, f"[match] reject_reasons: {dict(generator.reject_reasons)}")
    log(LogLevel.LOW, f"[match] llm outcomes: {dict(verifier.call_outcomes)}")

    return confirmed, potential_total, candidate_total


async def match(max_matches: int | None = None, on_confirm: Callable | None = None) -> MatchResult:
    """Run the pipeline.

    max_matches: stop as soon as this many pairs are confirmed (None = run to the end).
    on_confirm(pair, elapsed_seconds): called after each confirmed pair, e.g. to checkpoint it.
    """
    started = time.perf_counter()
    run = _RunState(started=started, max_matches=max_matches, on_confirm=on_confirm, last_progress=started)

    nlp = spacy.load("en_core_web_lg")

    preprocessor = MarketPreprocessor(nlp)
    lookup_table = LookupTable()
    generator = CandidatePairGenerator(nlp)
    verifier = LLM_Verifier()

    kalshi_client = KalshiClient()
    pm_client = PMClient()

    kalshi = await kalshi_client.list_all_markets()
    pm = await pm_client.list_all_markets()

    kalshi_complete = getattr(kalshi_client, "complete", True)
    pm_complete = getattr(pm_client, "complete", True)

    log(LogLevel.LOW, f"[match] fetched kalshi={len(kalshi)} pm={len(pm)}")
    if not (kalshi_complete and pm_complete):
        log(LogLevel.LOW, "[match] WARNING: a market list is partial; matches may be missed")

    kalshi_processed = [preprocessor.preprocess(m) for m in kalshi]
    pm_processed = [preprocessor.preprocess(m) for m in pm]

    for market in kalshi_processed + pm_processed:
        lookup_table.add(market)

    # Games first: they expire soonest.
    kalshi_processed.sort(key=lambda m: m.game is None)
    pm_processed.sort(key=lambda m: m.game is None)

    log(
        LogLevel.HIGH,
        f"[match] lookup table sizes | "
        f"kalshi_by_entity={len(lookup_table.kalshi_by_entity)} "
        f"pm_by_entity={len(lookup_table.pm_by_entity)} "
        f"kalshi_by_keyword_group={len(lookup_table.kalshi_by_keyword_group)} "
        f"pm_by_keyword_group={len(lookup_table.pm_by_keyword_group)}",
    )

    kalshi_matched_ids = set()
    pm_matched_ids = set()
    rejected_pairs = set()

    # Everything that can be confirmed without the model comes before its first (slow) question.
    # Its own generator, so that these comparisons are not counted twice in reject_reasons.
    by_rule = CandidatePairGenerator(nlp)

    def rule_only(source, candidate):
        pair = by_rule.evaluate(pm=candidate, k=source)
        return pair if pair and pair.rule_reason else None

    rule_matches, _, _ = _run_pass(
        "rules", [m for m in kalshi_processed if m.game], lookup_table, by_rule, verifier,
        kalshi_matched_ids, pm_matched_ids, rule_only, rejected_pairs, run,
    )

    kalshi_matches, potential_k, candidates_k = _run_pass(
        "kalshi", kalshi_processed, lookup_table, generator, verifier,
        kalshi_matched_ids, pm_matched_ids,
        lambda source, candidate: generator.evaluate(pm=candidate, k=source),
        rejected_pairs, run,
    )

    pm_matches, potential_p, candidates_p = _run_pass(
        "pm", pm_processed, lookup_table, generator, verifier,
        pm_matched_ids, kalshi_matched_ids,
        lambda source, candidate: generator.evaluate(pm=source, k=candidate),
        rejected_pairs, run,
    )

    return MatchResult(
        kalshi_matches=rule_matches + kalshi_matches,
        pm_matches=pm_matches,
        kalshi_fetched=len(kalshi),
        pm_fetched=len(pm),
        potential_matches=potential_k + potential_p,
        candidate_pairs=candidates_k + candidates_p,
        llm_outcomes=dict(verifier.call_outcomes),
        reject_reasons=dict(generator.reject_reasons),
        runtime_seconds=time.perf_counter() - started,
        kalshi_complete=kalshi_complete,
        pm_complete=pm_complete,
        stopped_early=run.limit_reached,
        cache_hits=dict(getattr(verifier, "cache_hits", {})),
    )
