"""Test doubles and factories shared by the test modules."""
import asyncio
import json as jsonlib
import types
from collections import Counter
from datetime import datetime, timezone

import spacy

import generate_pairs
import util.match_markets as match_markets
from util.market_processor import MarketPreprocessor
from util.match_markets import CandidatePair, CandidatePairGenerator

nlp = spacy.load("en_core_web_lg")
pre = MarketPreprocessor(nlp)


class TestGenerator(CandidatePairGenerator):
    __test__ = False

    def create_candidate_pair(self, pm_id, pm_q, k_id, k_q):
        """evaluate() for two bare question strings."""
        return self.evaluate(
            pre.preprocess(raw("polymarket", pm_id, pm_q)), pre.preprocess(raw("kalshi", k_id, k_q)),
        )


def new_generator():
    return TestGenerator(nlp)


# ----------------------------------------------------------------------
# Markets and pairs
# ----------------------------------------------------------------------
def raw(platform, market_id, question, **extra):
    """A market with just the fields the pipeline reads."""
    values = dict(
        platform=platform, market_id=market_id, question=question, match_key=question, url="",
        close_time=None, rules=f"{platform} rules", yes_label="", outcomes=("Yes", "No"),
    )
    values.update(extra)
    return types.SimpleNamespace(**values)


def processed(platform, market_id, question, **extra):
    return pre.preprocess(raw(platform, market_id, question, **extra))


def make_pair(**overrides):
    values = dict(
        polymarket_id="P1", polymarket_question="Will Lamine Yamal win the 2026 Ballon d'Or?",
        pm_deadline=(None, None), pm_cands=[], pm_rest=[],
        kalshi_id="K1", kalshi_question="Will Yamal win the Ballon d'Or in 2026?",
        k_deadline=(None, None), k_cands=[], k_rest=[],
        pm_close_time=datetime(2026, 12, 31, 23, 59, tzinfo=timezone.utc),
        k_close_time=datetime(2027, 1, 2, tzinfo=timezone.utc),
        pm_rules="PM RULES: resolves Yes if Yamal is awarded the 2026 Ballon d'Or.",
        k_rules="KALSHI RULES: pays out if Lamine Yamal wins the men's Ballon d'Or for 2026.",
        pm_yes_label="", k_yes_label="Lamine Yamal",
        pm_outcomes=("Yes", "No"), k_outcomes=("Yes", "No"),
    )
    values.update(overrides)
    return CandidatePair(**values)


# ----------------------------------------------------------------------
# Ollama
# ----------------------------------------------------------------------
GOOD = {"same_resolution": True, "yes_aligned": True, "differences": [], "reason": "identical award"}


def answer(differences, same_resolution=False, yes_aligned=True, reason="r"):
    """A stage-2 reply."""
    return {"same_resolution": same_resolution, "yes_aligned": yes_aligned, "differences": differences, "reason": reason}


class Ollama:
    """Patches httpx.post. `replies` is consumed in order and the last one repeats.
    A reply may be a dict or str, an Exception (raised), or a function of the payload."""

    def __init__(self, monkeypatch, replies):
        self.replies = list(replies)
        self.payloads = []
        monkeypatch.setattr(match_markets.httpx, "post", self.post)

    def post(self, url, json=None, timeout=None):
        self.payloads.append(json)
        reply = self.replies.pop(0) if len(self.replies) > 1 else self.replies[0]
        if callable(reply):
            reply = reply(json)
        if isinstance(reply, Exception):
            raise reply
        text = reply if isinstance(reply, str) else jsonlib.dumps(reply)

        class Response:
            def raise_for_status(self):
                pass

            def json(self):
                return {"response": text}

        return Response()


# ----------------------------------------------------------------------
# Whole-pipeline fakes
# ----------------------------------------------------------------------
class FakeClient:
    def __init__(self, markets, complete=True):
        self.markets = markets
        self.complete = complete

    async def list_all_markets(self):
        return self.markets


class ScriptedVerifier:
    """Stands in for LLM_Verifier: fixed stage-1 / stage-2 verdicts, every call recorded."""

    def __init__(self, stage1=True, stage2=True):
        self.call_outcomes = Counter()
        self.last_reason = "stage one says so"
        self.stage1, self.stage2 = stage1, stage2
        self.stage1_calls, self.stage2_calls = [], []

    def llm_check_pair(self, pair):
        self.stage1_calls.append((pair.kalshi_id, pair.polymarket_id))
        return self.stage1

    def verify_with_rules(self, pair):
        self.stage2_calls.append((pair.kalshi_id, pair.polymarket_id))
        pair.stage2_reasons = ["rules agree"]
        return self.stage2


class StageOneOnly:
    """A verifier without a stage 2 (every pair stage 1 approves is confirmed)."""

    def __init__(self, verdict=True):
        self.call_outcomes = Counter()
        self.last_reason = "ok"
        self.verdict = verdict
        self.asked = []

    def llm_check_pair(self, pair):
        self.asked.append((pair.kalshi_id, pair.polymarket_id))
        self.call_outcomes[f"match_{self.verdict}"] += 1
        return self.verdict

    def verify_with_rules(self, pair):
        return True


def run_match(monkeypatch, verifier, kalshi, pm, k_complete=True, pm_complete=True, **match_kwargs):
    monkeypatch.setattr(generate_pairs, "KalshiClient", lambda: FakeClient(kalshi, k_complete))
    monkeypatch.setattr(generate_pairs, "PMClient", lambda: FakeClient(pm, pm_complete))
    monkeypatch.setattr(generate_pairs, "LLM_Verifier", lambda: verifier)
    return asyncio.run(generate_pairs.match(**match_kwargs))
