"""
Stage 2 sets aside the model's "timing" objections ONLY when the title deadlines end on
exactly the same day. Every other kind of objection still rejects the pair.
"""
import sys
from pathlib import Path

import pytest

ROOT_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT_DIR))

import util.match_markets as mm
from util.match_markets import LLM_Verifier, same_deadline_window
from test_stage2 import GOOD, Ollama, make_pair

SAME_DAY = {"pm_deadline": ("by", "12-31-2026"), "k_deadline": ("before", "01-01-2027")}
ONE_DAY_OFF = {"pm_deadline": ("before", "12-31-2026"), "k_deadline": ("before", "01-01-2027")}


def answer(differences, same_resolution=False, yes_aligned=True, reason="r"):
    return {"same_resolution": same_resolution, "yes_aligned": yes_aligned, "differences": differences, "reason": reason}


def timing(detail="windows differ by one day"):
    return {"kind": "timing", "detail": detail}


@pytest.fixture(autouse=True)
def no_sleep(monkeypatch):
    monkeypatch.setattr(mm, "_sleep", lambda s: None)


def verdict(monkeypatch, replies, **pair_fields):
    Ollama(monkeypatch, replies)
    return LLM_Verifier().verify_with_rules(make_pair(**pair_fields))


# ----------------------------------------------------------------------
# same_deadline_window
# ----------------------------------------------------------------------
@pytest.mark.parametrize("d1, d2, expected", [
    (("by", "12-31-2026"), ("before", "01-01-2027"), True),
    (("by", "12-31-2026"), ("by", "12-31-2026"), True),
    (("before", "11-01-2026"), ("by", "10-31-2026"), True),
    (("before", "12-31-2026"), ("before", "01-01-2027"), False),
    (("by", "12-31-2026"), ("before", "12-31-2026"), False),
    (("before", "09-02-2026"), ("after", "08-30-2026"), False),  # overlapping is not the same window
    (("after", "08-30-2026"), ("after", "08-30-2026"), True),
    (None, ("by", "12-31-2026"), False),
    ((None, None), ("by", "12-31-2026"), False),
    (("by", None), ("by", "12-31-2026"), False),
    (("by", "garbage"), ("by", "12-31-2026"), False),
])
def test_same_deadline_window(d1, d2, expected):
    assert same_deadline_window(d1, d2) is expected
    assert same_deadline_window(d2, d1) is expected


# ----------------------------------------------------------------------
# Timing objections
# ----------------------------------------------------------------------
def test_timing_objection_is_set_aside_when_the_title_deadlines_are_the_same_day(monkeypatch):
    objection = answer([timing()], same_resolution=False)
    assert verdict(monkeypatch, [objection, objection], **SAME_DAY) is True


def test_timing_objection_in_only_one_order_is_also_set_aside(monkeypatch):
    assert verdict(monkeypatch, [answer([timing()]), GOOD], **SAME_DAY) is True


def test_timing_objection_still_rejects_when_the_deadlines_differ_by_a_day(monkeypatch):
    objection = answer([timing()])
    assert verdict(monkeypatch, [objection, objection], **ONE_DAY_OFF) is False


@pytest.mark.parametrize("fields", [
    {"pm_deadline": (None, None), "k_deadline": (None, None)},
    {"pm_deadline": ("by", "12-31-2026"), "k_deadline": (None, None)},
])
def test_timing_objection_still_rejects_when_a_deadline_is_missing(monkeypatch, fields):
    objection = answer([timing()])
    assert verdict(monkeypatch, [objection, objection], **fields) is False


def test_any_other_kind_of_objection_still_rejects_even_with_equal_deadlines(monkeypatch):
    for kind in ("subject", "threshold", "category", "source", "yes_alignment", "other"):
        objection = answer([{"kind": kind, "detail": "a real difference"}])
        assert verdict(monkeypatch, [objection, objection], **SAME_DAY) is False, kind


def test_a_real_difference_next_to_a_timing_one_still_rejects(monkeypatch):
    objection = answer([timing(), {"kind": "category", "detail": "Math Arena vs overall"}])
    assert verdict(monkeypatch, [objection, objection], **SAME_DAY) is False


def test_misaligned_yes_rejects_even_when_only_timing_was_listed(monkeypatch):
    objection = answer([timing()], yes_aligned=False)
    assert verdict(monkeypatch, [objection, objection], **SAME_DAY) is False


def test_a_bare_not_the_same_with_nothing_listed_stays_a_rejection(monkeypatch):
    bare = answer([], same_resolution=False)
    assert verdict(monkeypatch, [bare, bare], **SAME_DAY) is False


def test_plain_string_differences_count_as_material(monkeypatch):
    objection = answer(["windows differ by one day"], same_resolution=True)
    assert verdict(monkeypatch, [objection, objection], **SAME_DAY) is False


def test_blank_details_are_ignored(monkeypatch):
    clean = answer([{"kind": "other", "detail": "  "}, ""], same_resolution=True)
    assert verdict(monkeypatch, [clean, clean], **SAME_DAY) is True


def test_unknown_or_missing_kind_is_treated_as_material():
    assert LLM_Verifier._normalize_differences([{"detail": "x"}, {"kind": None, "detail": "y"}]) == [("other", "x"), ("other", "y")]


def test_kind_is_case_insensitive():
    assert LLM_Verifier._normalize_differences([{"kind": "TIMING", "detail": "d"}]) == [("timing", "d")]


# ----------------------------------------------------------------------
# Prompt and cache
# ----------------------------------------------------------------------
def test_prompt_asks_for_a_kind_on_every_difference():
    prompt = LLM_Verifier().build_rules_prompt(make_pair(**SAME_DAY), polymarket_first=True)
    assert '"kind": "timing|subject|threshold|category|source|yes_alignment|other"' in prompt
    assert '"timing"' in mm.RULES_SYSTEM_PROMPT and "ONLY differences about dates" in mm.RULES_SYSTEM_PROMPT


def test_cached_details_keep_the_kind_of_each_difference(monkeypatch, tmp_path):
    import util.verdict_cache as verdict_cache
    objection = answer([timing(), {"kind": "category", "detail": "Math Arena vs overall"}])
    Ollama(monkeypatch, [objection, objection])
    cache = verdict_cache.VerdictCache(str(tmp_path / "v.jsonl"))

    assert LLM_Verifier(cache=cache).verify_with_rules(make_pair(**SAME_DAY)) is False

    stored = cache.records(stage=2)[0]["details"]["differences"]
    assert stored[0] == ["timing: windows differ by one day", "category: Math Arena vs overall"]
