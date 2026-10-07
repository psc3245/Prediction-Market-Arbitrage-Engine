"""Persistent store of LLM verdicts, so a rerun never asks the model the same question twice.

A verdict is keyed by a hash of EVERYTHING the model would see (model name, system
prompt, rendered prompt, options). Changing a prompt, a market's rules or the model
therefore changes the key automatically, and an old verdict can never be reused for
a question that is no longer the same one.

Storage is an append-only JSON-lines file, so a crash loses nothing already written
and several runs can add to it.
"""
import hashlib
import json
import os
import time

from util.log import log, LogLevel

DEFAULT_PATH = os.path.join("data", "verdicts.jsonl")

# The cache instance LLM_Verifier uses when none is passed. None = caching off.
# main.py and run_sample.py turn it on; tests leave it off so they stay hermetic.
ACTIVE: "VerdictCache | None" = None


def make_key(*parts) -> str:
    """Stable hash of the exact content a verdict was produced from."""
    digest = hashlib.sha256()
    for part in parts:
        digest.update(json.dumps(part, sort_keys=True, default=str).encode("utf-8"))
        digest.update(b"\x00")
    return digest.hexdigest()


class VerdictCache:
    def __init__(self, path: str):
        self.path = path
        self._records: dict[str, dict] = {}
        self._load()

    def _load(self) -> None:
        if not os.path.exists(self.path):
            return

        skipped = 0
        with open(self.path) as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                try:
                    record = json.loads(line)
                    key = record["key"]
                    if not isinstance(record.get("verdict"), bool):
                        raise ValueError("verdict is not a boolean")
                except (ValueError, KeyError, TypeError):
                    skipped += 1
                    continue
                self._records[key] = record  # a later line for the same key wins

        log(
            LogLevel.LOW,
            f"[verdict_cache] loaded {len(self._records):,} verdicts from {self.path}"
            + (f" ({skipped} unreadable lines skipped)" if skipped else ""),
        )

    def __len__(self) -> int:
        return len(self._records)

    def get(self, key: str) -> dict | None:
        return self._records.get(key)

    def put(self, key: str, *, stage: int, kalshi_id: str, polymarket_id: str, verdict: bool,
            reasons: list[str], details: dict | None = None) -> None:
        """Store a definitive verdict. Only True/False are ever cached, never 'no verdict'."""
        if not isinstance(verdict, bool):
            return

        record = {
            "key": key,
            "stage": stage,
            "kalshi_id": kalshi_id,
            "polymarket_id": polymarket_id,
            "verdict": verdict,
            "reasons": [r for r in reasons if isinstance(r, str)],
            "details": details or {},
            "saved_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
        }
        self._records[key] = record

        directory = os.path.dirname(self.path)
        if directory:
            os.makedirs(directory, exist_ok=True)
        with open(self.path, "a") as f:
            f.write(json.dumps(record) + "\n")

    def records(self, stage: int | None = None) -> list[dict]:
        return [r for r in self._records.values() if stage is None or r["stage"] == stage]


def use(path: str | None) -> "VerdictCache | None":
    """Turn the shared cache on (path) or off (None)."""
    global ACTIVE
    ACTIVE = VerdictCache(path) if path else None
    return ACTIVE
