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
    for kind in ("subject", "threshold", "category", "yes_alignment", "other"):
        objection = answer([{"kind": kind, "detail": "a real difference"}])
        assert verdict(monkeypatch, [objection, objection], **SAME_DAY) is False, kind


def test_a_real_difference_next_to_a_timing_one_still_rejects(monkeypatch):
    objection = answer([timing(), {"kind": "category", "detail": "Math Arena vs overall"}])
    assert verdict(monkeypatch, [objection, objection], **SAME_DAY) is False


def test_an_unexplained_alignment_flag_does_not_reject_when_the_evidence_is_clean(monkeypatch):
    # Both markets are plain "will X happen" questions: the flag explains nothing, the list is clean.
    noisy = answer([timing()], yes_aligned=False)
    assert verdict(monkeypatch, [noisy, noisy], **SAME_DAY) is True


def test_alignment_flag_is_binding_when_the_yes_options_could_be_opposite_sides(monkeypatch):
    noisy = answer([{"kind": "risk", "detail": "different tie rules"}], yes_aligned=False)
    sides = dict(pm_yes_label="Lakers", k_yes_label="Celtics")
    assert verdict(monkeypatch, [noisy, noisy], **sides) is False


def test_alignment_flag_is_not_binding_when_the_yes_options_share_a_word(monkeypatch):
    noisy = answer([{"kind": "risk", "detail": "different tie rules"}], yes_aligned=False)
    same_side = dict(pm_yes_label="Christian Leroy Duncan", k_yes_label="Christian Duncan")
    assert verdict(monkeypatch, [noisy, noisy], **same_side) is True


@pytest.mark.parametrize("pm_label, k_label, expected", [
    ("Lakers", "Celtics", True),
    ("Los Angeles Lakers", "Boston Celtics", True),
    ("Christian Leroy Duncan", "Christian Duncan", False),
    ("Utah", "Utah Hockey Club", False),
    ("", "Celtics", False),
    ("Lakers", "", False),
    ("", "", False),
    ("The Lakers", "the", False),
])
def test_labels_disagree(pm_label, k_label, expected):
    assert LLM_Verifier._labels_disagree(make_pair(pm_yes_label=pm_label, k_yes_label=k_label)) is expected


def test_a_correctly_aligned_opposite_label_pair_still_passes(monkeypatch):
    # Different words but the model confirms alignment: nothing to reject.
    assert verdict(monkeypatch, [GOOD, GOOD], pm_yes_label="Dodgers", k_yes_label="Los Angeles D") is True


def test_listed_material_difference_always_wins_over_clean_flags(monkeypatch):
    objection = answer([{"kind": "category", "detail": "global vs US list"}], same_resolution=True, yes_aligned=True)
    assert verdict(monkeypatch, [objection, objection]) is False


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
    assert '"kind": "timing|subject|threshold|category|yes_alignment|risk|other"' in prompt
    assert '"timing"' in mm.RULES_SYSTEM_PROMPT and "dates or windows only" in mm.RULES_SYSTEM_PROMPT


def test_cached_details_keep_the_kind_of_each_difference(monkeypatch, tmp_path):
    import util.verdict_cache as verdict_cache
    objection = answer([timing(), {"kind": "category", "detail": "Math Arena vs overall"}])
    Ollama(monkeypatch, [objection, objection])
    cache = verdict_cache.VerdictCache(str(tmp_path / "v.jsonl"))

    assert LLM_Verifier(cache=cache).verify_with_rules(make_pair(**SAME_DAY)) is False

    stored = cache.records(stage=2)[0]["details"]["differences"]
    assert stored[0] == ["timing: windows differ by one day", "category: Math Arena vs overall"]


# ----------------------------------------------------------------------
# Fine print (sources, tie-breaks, ...) is a note, not a reason to reject
# ----------------------------------------------------------------------
@pytest.mark.parametrize("kind", ["risk", "source", "resolution", "RISK"])
def test_fine_print_differences_never_reject(monkeypatch, kind):
    note = answer([{"kind": kind, "detail": "different tie-break rules"}], same_resolution=True)
    assert verdict(monkeypatch, [note, note], **SAME_DAY) is True


def test_fine_print_does_not_save_a_pair_with_a_real_difference(monkeypatch):
    mixed = answer([
        {"kind": "risk", "detail": "different source"},
        {"kind": "category", "detail": "global vs US list"},
    ])
    assert verdict(monkeypatch, [mixed, mixed], **SAME_DAY) is False


def test_fine_print_is_recorded_on_the_pair(monkeypatch):
    note = answer([{"kind": "source", "detail": "ESPN vs Sleeper"}, {"kind": "risk", "detail": "tie-break differs"}], same_resolution=True)
    Ollama(monkeypatch, [note, note])
    pair = make_pair(**SAME_DAY)

    assert LLM_Verifier().verify_with_rules(pair) is True
    assert pair.stage2_risks == ["ESPN vs Sleeper", "tie-break differs"]


def test_a_pair_with_no_fine_print_has_no_risks(monkeypatch):
    Ollama(monkeypatch, [GOOD, GOOD])
    pair = make_pair()
    assert LLM_Verifier().verify_with_rules(pair) is True
    assert pair.stage2_risks == []


def test_report_lists_fine_print(monkeypatch):
    import main as main_module
    import generate_pairs
    result = generate_pairs.MatchResult(kalshi_matches=[make_pair(stage2_risks=["ESPN vs Sleeper"], stage2_reasons=["same"])])
    report = main_module.format_report(result)
    assert "fine print differs: ESPN vs Sleeper" in report
    assert main_module.result_to_dict(result)["pairs"][0]["stage2_risks"] == ["ESPN vs Sleeper"]


def test_rules_text_shown_to_the_model_is_trimmed_to_the_core():
    assert mm.RULES_CHAR_LIMIT <= 1500
    prompt = LLM_Verifier().build_rules_prompt(make_pair(pm_rules="x" * 5000), polymarket_first=True)
    assert "x" * (mm.RULES_CHAR_LIMIT + 1) not in prompt and "[...truncated]" in prompt


# ----------------------------------------------------------------------
# Reclassification of two kinds of model noise (seen in the real calibration run)
# ----------------------------------------------------------------------
norm = LLM_Verifier._normalize_differences


@pytest.mark.parametrize("detail", [
    "Market A does not specify Brendan Allen as the opponent while Market B specifies Brendan Allen.",
    "Market A does not mention the resolution source while Market B uses credible reporting.",
    "The opponent is not specified in Market A.",
    "Market B is silent on postponements.",
    "There is no mention of ties in market A.",
    "Market A doesn't state a tie-break.",
])
def test_one_market_staying_silent_is_fine_print_not_a_difference(detail):
    assert norm([{"kind": "subject", "detail": detail}]) == [("risk", detail)]


@pytest.mark.parametrize("detail", [
    "Market A does not require interaction while Market B requires a meeting.",
    "Market A does not include temporary absences, Market B does.",
    "Market A resolves on any cessation while Market B requires an announcement.",
])
def test_a_real_difference_phrased_with_not_is_not_mistaken_for_silence(detail):
    assert norm([{"kind": "threshold", "detail": detail}])[0][0] == "threshold"


def test_silence_is_set_aside_so_the_pair_passes(monkeypatch):
    objection = answer([{"kind": "subject", "detail": "Market A does not specify the opponent while Market B does."}])
    assert verdict(monkeypatch, [GOOD, objection]) is True


@pytest.mark.parametrize("detail", [
    "Market A resolves YES if released before Oct 16, 2026; Market B resolves YES if released by Oct 15, 2026.",
    "Market A requires it by November 1, 2026 while Market B requires it by Oct 31, 2026.",
    "The deadlines differ between the two markets.",
    "Market A closes at 11:59 PM ET, Market B at midnight.",
])
def test_date_only_complaints_are_timing_when_the_deadlines_are_known_to_match(detail):
    assert norm([{"kind": "threshold", "detail": detail}], timing_settled=True) == [("timing", detail)]
    assert norm([{"kind": "threshold", "detail": detail}], timing_settled=False) == [("threshold", detail)], (
        "without matching title deadlines nothing is relabelled"
    )


@pytest.mark.parametrize("detail", [
    "Market A requires an official announcement by Oct 31, 2026 while Market B requires actual departure by Oct 31, 2026.",
    "Market A resolves on any period out of office before January 1, 2027.",
    "Market A is the global list for December 31, 2026 while Market B is the US list.",
    "Market A needs at least 9 goals by Jul 20, 2026, Market B needs more than 9.",
    "Market A is for the top 5 finishers by December 1, 2026.",
])
def test_a_complaint_about_more_than_dates_is_never_relabelled_as_timing(detail):
    assert norm([{"kind": "threshold", "detail": detail}], timing_settled=True)[0][0] == "threshold"


def test_date_complaint_labelled_threshold_passes_only_with_matching_title_deadlines(monkeypatch):
    nit = answer([{"kind": "threshold", "detail": "Market A resolves before Oct 16, 2026; Market B by Oct 15, 2026."}])
    assert verdict(monkeypatch, [nit, nit], **SAME_DAY) is True
    assert verdict(monkeypatch, [nit, nit], **ONE_DAY_OFF) is False


def test_risk_kinds_are_not_relabelled_even_if_they_mention_dates():
    assert norm([{"kind": "risk", "detail": "Deadline is 11:59 PM ET on Oct 31"}], timing_settled=True)[0][0] == "risk"


# ----------------------------------------------------------------------
# Silence only counts as wording for subject details, never for category / numbers / side
# ----------------------------------------------------------------------
@pytest.mark.parametrize("kind", ["category", "threshold", "yes_alignment", "timing"])
def test_silence_about_a_category_or_number_stays_a_real_difference(kind):
    detail = "Market A does not specify a category while Market B specifies 'Math'."
    assert norm([{"kind": kind, "detail": detail}])[0][0] == kind


def test_the_math_arena_pair_is_still_rejected(monkeypatch):
    objection = answer([{"kind": "category", "detail": "Market A does not specify a category while Market B specifies 'Math'."}])
    assert verdict(monkeypatch, [objection, objection], **SAME_DAY) is False


@pytest.mark.parametrize("kind", ["subject", "other"])
def test_silence_about_a_subject_detail_is_still_wording(kind):
    detail = "Market A does not specify Brendan Allen as the opponent while Market B does."
    assert norm([{"kind": kind, "detail": detail}])[0][0] == "risk"


def test_specificity_nitpicks_about_names_are_wording():
    detail = "The markets differ in the specificity of the song title and artist name."
    assert norm([{"kind": "subject", "detail": detail}])[0][0] == "risk"


# ----------------------------------------------------------------------
# Fine print: cancellations, ties, postponements, multiple winners
# ----------------------------------------------------------------------
@pytest.mark.parametrize("detail", [
    "The markets have different resolution rules for cancellation and postponement.",
    "Market A resolves 50-50 if the fight is canceled, Market B refunds.",
    "In case of multiple winners, Market A splits payouts and Market B picks the first alphabetically.",
    "Market A and Market B handle ties differently.",
    "Market A uses TradingView as the resolution source while Market B uses ICE Data.",
    "Different treatment of the case where no winner is declared.",
])
@pytest.mark.parametrize("kind", ["threshold", "other", "yes_alignment", "subject"])
def test_fine_print_is_set_aside_whatever_label_the_model_gave_it(detail, kind):
    assert norm([{"kind": kind, "detail": detail}])[0][0] == "risk"


@pytest.mark.parametrize("detail", [
    "Market A resolves on an announcement while Market B resolves if canceled.",
    "Market A requires exactly 25 bps; if the meeting is postponed Market B differs.",
    "Market A is the global list; ties are broken differently.",
    "Market A requires at least 9 goals, and ties are handled differently.",
    "Market A is about a different team; cancellation is handled the same.",
])
def test_fine_print_never_hides_a_real_difference_mentioned_alongside_it(detail):
    assert norm([{"kind": "threshold", "detail": detail}])[0][0] == "threshold"


def test_a_pair_whose_only_objection_is_fine_print_passes(monkeypatch):
    dwts = answer([{"kind": "yes_alignment", "detail": "In case of multiple winners, the markets split payouts differently."}])
    assert verdict(monkeypatch, [dwts, dwts]) is True


def test_fine_print_is_listed_on_the_pair(monkeypatch):
    note = answer([{"kind": "threshold", "detail": "Different rules for cancellation and postponement."}])
    Ollama(monkeypatch, [note, note])
    pair = make_pair()
    assert LLM_Verifier().verify_with_rules(pair) is True
    assert pair.stage2_risks == ["Different rules for cancellation and postponement."]
