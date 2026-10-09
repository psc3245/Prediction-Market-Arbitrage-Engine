# Prediction Market Matcher

Finds markets on different prediction-market platforms (currently Kalshi and
Polymarket) that resolve to the same real-world event. The output is a list of
confirmed pairs. Trading and arbitrage math are out of scope here.

Precision matters more than recall: a wrong pair is far worse than a missed one.

## How it works

1. **Collect** (`market_collection/`): each client downloads every open market that
   passes its filters into a common `Market` (title, resolution rules, what YES
   means, outcomes, close time). Clients retry timeouts, 429s, 5xx and bad JSON
   with backoff, skip malformed markets, never cap the count, and flag
   `complete = False` if a page kept failing, so a partial list is never mistaken
   for a full one.
   - Kalshi: open, not multivariate, 24h volume >= 1, closing within 120 days.
   - Polymarket: open and accepting orders, 24h volume >= 10, liquidity > 500,
     ending within 120 days (filters are sent to the API and re-checked locally).
2. **Preprocess** (`util/market_processor.py`): each market is analysed once
   (deadline, entities, keyword groups, team matchup, negation, numeric
   thresholds) and indexed in a `LookupTable` that proposes candidate
   counterparts.
3. **Deterministic checks** (`util/match_markets.py`, `CandidatePairGenerator.evaluate`):
   deadline, negation, numeric thresholds, team matchup, entity/keyword overlap.
   Every rejection is counted in `reject_reasons`.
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

## Running

```bash
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
python -m spacy download en_core_web_lg
ollama pull qwen2.5:14b && ollama serve   # separate terminal

python main.py            # live run; prints an effectiveness report
python main.py --log high # also log every market and LLM verdict
python main.py --log off  # silent until the final report
```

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
