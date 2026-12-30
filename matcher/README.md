# Prediction Market Matcher

Finds markets on Kalshi and **Polymarket US** that are the same bet, and writes them to a
JSON file the C# engine can load. It does no trading and no arbitrage math.

Precision matters more than recall: a wrong pair is far worse than a missed one.

## Quick start

You need Python 3.12 and [Ollama](https://ollama.com). No API keys: both market lists are public.

```bash
cd matcher
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt      # includes the spaCy language model (about 400 MB)
ollama pull qwen2.5:14b              # once, about 9 GB
ollama serve                         # leave running in a second terminal (or use the Ollama app)
```

Then:

```bash
python run_sample.py --dry-run       # no Ollama: shows which pairs would be checked
python main.py --max-matches 20      # short real run
python main.py                       # full run
```

The pairs are written to `data/markets.json`. Standard game bets need no model and are done
within about 5 minutes. The rest (about 2,000 pairs in December 2026) go to the local model at
4-5 a minute on an M1 Pro, so a full run takes about 7 hours. The file is refreshed
every minute while pairs are being found. You can press Ctrl+C at any time: what was
confirmed so far is written, and model answers are cached, so the next run does not ask again.

Games are over within days, so rerun it daily.

| `main.py` option | Meaning |
| - | - |
| `--out PATH` | where to write the pairs (default `data/markets.json`) |
| `--max-matches N` | stop after N confirmed pairs |
| `--window-days N` | only markets closing within N days (default 120). Season-long markets need more: Kalshi's 2027 NBA title market closes in July 2029 |
| `--log off/low/high` | how much to print |
| `--verdicts PATH`, `--no-verdict-cache` | use another model-answer cache, or none |

## Output for the C# engine

`Markets` has the shape of the engine's own `engine/src/CLI/markets.json`, so the engine can
read this file as it is. The other fields are extra and can be ignored.

```json
{
  "SchemaVersion": 1,
  "GeneratedAt": "2026-12-30T02:10:00Z",
  "Complete": true,
  "Markets": [
    {
      "Name": "Dallas wins (New York G vs Dallas, Jan 3)",
      "Kalshi": "<Kalshi ticker>",
      "Polymarket": "<Polymarket US slug>",
      "KalshiTitle": "...",
      "PolymarketTitle": "...",
      "ClosesAt": "2027-01-05T18:00:00Z",
      "ConfirmedBy": "rule",
      "Risks": []
    }
  ],
  "InvertedMarkets": []
}
```

| Field | Meaning |
| - | - |
| `Markets` | Buying the Polymarket instrument is the same bet as buying Kalshi YES. Compare the two books directly |
| `InvertedMarkets` | Same fields, but Kalshi YES equals **selling** the Polymarket instrument: its YES ask is `1 - best bid`, its YES bid is `1 - best ask`. Kept apart so that code reading only `Markets` cannot get the direction wrong |
| `Polymarket` | The slug used by the order-book WebSocket (`marketSlugs`). A slug can be in both lists |
| `Complete` | `false` while a run is going, if it was stopped early, or if a market list could not be fully downloaded |
| `ClosesAt` | The earlier of the two platforms' close times (UTC), or `null` |
| `ConfirmedBy` | `rule`: a standard game bet with identical teams, date, side, period and number; its fine print was not compared. `model`: approved by both LLM stages |
| `Risks` | (`model` pairs) Fine print that differs, such as cancellation rules. Worth reading before trading a pair |

To hand the pairs to the engine, write them straight over its file (this replaces the pairs in it):

```bash
python main.py --out ../engine/src/CLI/markets.json
```

The file is replaced in one step, so a reader never sees half of it, and a run that confirms
nothing (Ollama not running, for example) leaves the old file alone.

## How it works

1. **Collect** (`market_collection/`): each client downloads every open market that
   passes its filters into a common `Market` (title, resolution rules, what YES
   means, outcomes, close time). Clients retry timeouts, 429s, 5xx and bad JSON
   with backoff, skip malformed markets, never cap the count, and flag
   `complete = False` if a page kept failing, so a partial list is never mistaken
   for a full one.
   - Kalshi: open, not multivariate, 24h volume >= 1, closing within 120 days, and a real
     yes/no bet (contracts with a payout schedule are skipped).
   - Polymarket US (`gateway.polymarket.us/v1/markets`): open, quoted on both sides,
     ending within 120 days. The API publishes no volume or liquidity. Up/Down price windows
     are left out, since they expire before a run finishes. A market is one instrument with
     a long and a short side; a two-team market is matched on both, a spread on the side
     that gives points.
   - Game titles do not say which game they are about ("Michigan St. wins"), so for games
     the title is taken from the first sentence of the rules, on both platforms.
2. **Preprocess** (`util/market_processor.py`): each market is analysed once
   (deadline, entities, keyword groups, team matchup, negation, numeric
   thresholds) and indexed in a `LookupTable` that proposes candidate
   counterparts.
3. **Deterministic checks** (`util/match_markets.py`, `CandidatePairGenerator.evaluate`):
   deadline, negation, numeric thresholds, team matchup, entity/keyword overlap.
   Price markets must settle at the same time of day. Games (`util/games.py`) must have the
   same teams, date, sport, period, side, player and unit. Combined half-time/full-time
   bets are always rejected.
   Every rejection is counted in `reject_reasons`.
   A standard game bet (winner, spread, total or team total in basketball, football or
   hockey) whose facts are all identical is confirmed here, without the LLM. Its fine print
   (postponement, cancellation) is not compared.
4. **LLM stage 1** (titles): a local Ollama model (`qwen2.5:14b`) gives a strict
   true/false verdict. Anything that is not a real JSON boolean is "no verdict".
5. **LLM stage 2** (full information): for pairs stage 1 approved, the model sees
   both markets' resolution rules, YES meanings, outcomes and close times, and is
   asked twice with the markets in swapped order. The pair is confirmed only if
   both answers say it is the same bet, YES is aligned, and no material
   difference is listed.
6. `generate_pairs.py` ties it together; each market is matched at most once and a
   pair the LLM rejected is never asked twice.

Shared text extraction lives in `util/text_extraction.py`; word lists and team
tables in `util/constants.py`.

## Reports

`main.py` prints a funnel (markets fetched, blocking candidates, deterministic
rejects, LLM calls, confirmed pairs), reject-reason, LLM-outcome and stage-2
breakdowns, and every confirmed pair with both stages' reasons for manual review.
The same data is saved as JSON in `data/match_report_<timestamp>.json`. A warning
is printed if either market list was partial.

Log verbosity is the global `LOG_LEVEL` in `util/log.py` (`OFF`, `LOW`, `HIGH`).

### Verdict cache

Every LLM answer (stage 1 and stage 2, with its reasons) is appended to
`data/verdicts.jsonl` the moment it is produced, and reused on later runs, so a
rerun after a code change only asks the model about pairs it has never seen.
Each verdict is keyed by a hash of everything the model saw (model, system
prompt, rendered prompt, options), so changing a prompt, a market's rules or the
model invalidates the old answer automatically. Only definitive true/false
answers are stored, never failures.

```bash
python main.py --verdicts path/to/file.jsonl   # use a different cache file
python main.py --no-verdict-cache              # ask everything again, read/write nothing
python run_sample.py --review-rejections       # list the stage-2 rejections saved in the cache
```

### Deadlines

Two deadlines must end on the same day. "By X" includes X and "before X" does
not, so "before Jan 1" matches "by Dec 31" but not "before Dec 31".

## Looking at the output: `run_sample.py`

```bash
python run_sample.py --dry-run            # no Ollama: funnel + the pairs that WOULD be sent to the LLM
python run_sample.py --max-llm 50         # real LLM on only the first 50 candidate pairs
python run_sample.py --compare data/match_report_X.json   # run, then diff against a saved report
python run_sample.py --diff OLD.json NEW.json             # diff two saved reports, no run
```

Downloaded markets are cached in `data/markets_cache.pkl` (reruns skip the
download; `--refresh` re-downloads; partial downloads are never cached).

## Tests

```bash
pytest tests/ -m "not llm"   # fast, no network
pytest tests/ -m llm         # needs Ollama running (slow: stage 2 prompts are long)
```

## Adding a platform

Write a `MarketClient` (see `market_collection/common.py`) whose `list_all_markets()` returns
`Market` objects; `market_collection/common.py` has the retrying HTTP and
pagination helpers. N-platform matching is the next phase and is not wired up yet.
