"""
Measure the stage-2 prompt on REAL pairs before trusting it with an overnight run.

  positives: pairs from a previous report that should still be confirmed
  negatives: pairs that are known to be different bets and must be rejected

    python calibrate_stage2.py --report data/match_report_20261007_045208.json --positives 24 --save-answers answers.json
    python calibrate_stage2.py --report data/match_report_20261007_045208.json --positives 24 --replay answers.json   # instant

Needs `ollama serve` and the market cache (data/markets_cache.pkl). Stage 2 takes
~15-30 s per pair, so 30-40 pairs is roughly a 15 minute check.
"""
import argparse
import json
import pickle
import random
import time
from collections import Counter

import spacy

from util.market_processor import MarketPreprocessor
from util.match_markets import CandidatePairGenerator, LLM_Verifier

# Pairs from the first full run that are NOT the same bet, found by reading them.
# (kalshi_id, polymarket_id): why they differ.
KNOWN_NEGATIVES = {
    ("KXTRUMPOUT27-27-DJT", "2750306"): "Polymarket is the NEXT world leader out, Kalshi is Trump leaving at all",
    ("KXHEGSETHANNOUNCEOUT-26AUG-27JAN01", "1811265"): "Kalshi: announces departure; Polymarket: actually out",
    ("KXCBDCHILE-26OCT27-C25", "5364731"): "Kalshi: any cut of 1-25 bps; Polymarket: exactly 25 bps",
    ("KXAISPIKE-27-1600", "1831673"): "overall arena score vs the Math Arena category",
}

# Pairs stage 1 approved in the second run that are different bets (matched by question text).
NEGATIVE_TEXT = [
    ("Kim Jong Un before Jan 1, 2027", "Trump visit North Korea in 2026"),
    ("Putin and Zelenskyy meet in person", "Putin and Zelenskyy shake hands"),
    ("Erling Haaland be in the Top 5 rank on Google", "Most Searched People in the US"),
]


def build_pair(gen, pre, k_market, pm_market):
    return gen.evaluate(pre.preprocess(pm_market), pre.preprocess(k_market))


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--report", required=True, help="a match_report_*.json whose pairs should still be confirmed")
    parser.add_argument("--positives", type=int, default=24)
    parser.add_argument("--seed", type=int, default=1)
    parser.add_argument("--verdicts", default="data/verdicts.jsonl", help="used only to find extra known negatives")
    parser.add_argument("--save-answers", metavar="FILE", help="save the model's raw answers so decision logic can be re-scored with --replay")
    parser.add_argument("--replay", metavar="FILE", help="re-score saved raw answers through the current decision logic (no model calls)")
    args = parser.parse_args()

    nlp = spacy.load("en_core_web_lg")
    pre, gen = MarketPreprocessor(nlp), CandidatePairGenerator(nlp)
    cache = pickle.load(open("data/markets_cache.pkl", "rb"))
    kalshi = {m.market_id: m for m in cache["kalshi"]}
    pm = {m.market_id: m for m in cache["pm"]}

    known_fp = {key for key in KNOWN_NEGATIVES}
    report_pairs = json.load(open(args.report))["pairs"]
    candidates = [
        p for p in report_pairs
        if (p["kalshi_id"], p["polymarket_id"]) not in known_fp
        and p["kalshi_id"] in kalshi and p["polymarket_id"] in pm
    ]
    rng = random.Random(args.seed)
    positives = rng.sample(candidates, min(args.positives, len(candidates)))
    print(f"positives: {len(positives)} sampled from {len(candidates)} report pairs still in the market cache")

    negatives = []
    for (k_id, p_id), why in KNOWN_NEGATIVES.items():
        if k_id in kalshi and p_id in pm:
            negatives.append((k_id, p_id, why))
    try:
        for line in open(args.verdicts):
            record = json.loads(line)
            details = record.get("details", {})
            for k_text, p_text in NEGATIVE_TEXT:
                if record["stage"] == 2 and k_text in details.get("kalshi_question", "") and p_text in details.get("polymarket_question", ""):
                    if record["kalshi_id"] in kalshi and record["polymarket_id"] in pm:
                        negatives.append((record["kalshi_id"], record["polymarket_id"], f"{k_text} / {p_text}"))
    except FileNotFoundError:
        pass
    negatives = list({(k, p): (k, p, w) for k, p, w in negatives}.values())
    print(f"negatives: {len(negatives)} known different bets")

    verifier = LLM_Verifier(cache=None)
    rows = []

    # Raw model answers, keyed by pair and ordering. With --replay no model is called at
    # all: the same answers go through whatever decision logic is in the code now.
    raw_answers = json.load(open(args.replay)) if args.replay else {}

    if args.replay:
        verifier._ask_rules = lambda pair, polymarket_first: raw_answers.get(
            f"{pair.kalshi_id}|{pair.polymarket_id}|{polymarket_first}"
        )
    else:
        ask_model = verifier._ask_rules

        def capture(pair, polymarket_first):
            answer = ask_model(pair, polymarket_first)
            raw_answers[f"{pair.kalshi_id}|{pair.polymarket_id}|{polymarket_first}"] = answer
            return answer

        verifier._ask_rules = capture

    def run(kind, k_id, p_id, label):
        pair = build_pair(gen, pre, kalshi[k_id], pm[p_id])
        if pair is None:
            rows.append((kind, False, "filtered before the LLM", label, []))
            return
        started = time.time()
        verdict = verifier.verify_with_rules(pair)
        rows.append((kind, verdict, f"{time.time() - started:.0f}s", label, pair.stage2_reasons))
        mark = "ACCEPT" if verdict else ("REJECT" if verdict is False else "NO VERDICT")
        print(f"  [{kind}] {mark:<10} {label[:110]}   ({time.time() - started:.0f}s)", flush=True)

    for p in positives:
        run("should accept", p["kalshi_id"], p["polymarket_id"], p["kalshi_question"])
    for k_id, p_id, why in negatives:
        run("should REJECT", k_id, p_id, why)

    pos = [r for r in rows if r[0] == "should accept"]
    neg = [r for r in rows if r[0] == "should REJECT"]
    accepted = sum(1 for r in pos if r[1] is True)
    caught = sum(1 for r in neg if r[1] is not True)
    print()
    print(f"recall on previously confirmed pairs: {accepted}/{len(pos)}")
    print(f"known different bets rejected:        {caught}/{len(neg)}")
    print("outcomes:", dict(verifier.call_outcomes))
    if args.save_answers and not args.replay:
        json.dump(raw_answers, open(args.save_answers, "w"), indent=1)
        print(f"raw answers saved to {args.save_answers} (re-score with --replay)")
    for kind, verdict, _, label, reasons in rows:
        if (kind == "should accept" and verdict is not True) or (kind == "should REJECT" and verdict is True):
            print(f"\nWRONG [{kind}] {label[:110]}")
            for reason in reasons:
                print("    ", reason[:200])


if __name__ == "__main__":
    main()
