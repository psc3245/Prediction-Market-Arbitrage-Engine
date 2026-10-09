"""LLM verification against a scripted Ollama: stage 1, stage 2, decision logic, retries, logging, verdict cache."""
import json

import httpx
import pytest

import util.log as log_module
import util.match_markets as match_markets
import util.verdict_cache as verdict_cache
from helpers import GOOD, Ollama, answer, make_pair
from util.log import LogLevel, log
from util.match_markets import LLM_Verifier, same_deadline_window

SAME_DAY = {"pm_deadline": ("by", "12-31-2026"), "k_deadline": ("before", "01-01-2027")}
ONE_DAY_OFF = {"pm_deadline": ("before", "12-31-2026"), "k_deadline": ("before", "01-01-2027")}
norm = LLM_Verifier._normalize_differences


def timing(detail="windows differ by one day"):
    return {"kind": "timing", "detail": detail}


def verdict(monkeypatch, replies, **pair_fields):
    Ollama(monkeypatch, replies)
    return LLM_Verifier().verify_with_rules(make_pair(**pair_fields))


# ----------------------------------------------------------------------
# Stage 1: only a real JSON boolean is a verdict
# ----------------------------------------------------------------------
@pytest.mark.parametrize("reply, expected, outcome", [
    ('{"match": true, "reason": "r"}', True, "match_True"),
    ('{"match": false, "reason": "r"}', False, "match_False"),
    ('{"match": "true", "reason": "r"}', None, "match_invalid"),
    ('{"match": 1, "reason": "r"}', None, "match_invalid"),
    ('{"reason": "no verdict key"}', None, "match_invalid"),
    ("not json at all", None, "parse_failure"),
])
def test_stage1_verdict_is_strictly_boolean(monkeypatch, reply, expected, outcome):
    Ollama(monkeypatch, [reply])
    verifier = LLM_Verifier()

    assert verifier.llm_check_pair(make_pair()) is expected
    assert verifier.call_outcomes[outcome] == 1


def test_stage1_request_shape(monkeypatch):
    ollama = Ollama(monkeypatch, [{"match": True, "reason": "r"}])
    LLM_Verifier().llm_check_pair(make_pair())
    payload = ollama.payloads[0]

    assert payload["options"]["temperature"] == 0.0
    assert "temperature" not in payload, "Ollama ignores a top-level temperature"
    assert payload["format"] == "json" and payload["stream"] is False
    assert payload["system"] == match_markets.VERIFIER_SYSTEM_PROMPT
    assert match_markets.VERIFIER_SYSTEM_PROMPT not in payload["prompt"], "shared rules belong in the system prompt only"


def test_stage1_prompt_states_what_yes_means():
    verifier = LLM_Verifier()
    labelled = verifier.build_pair_verification_prompt(make_pair(pm_yes_label="Barnsley", k_yes_label="Barnsley"))
    assert labelled.count("YES means: Barnsley") == 2
    plain = verifier.build_pair_verification_prompt(make_pair(pm_yes_label="", k_yes_label=""))
    assert plain.count("YES means: the question as written") == 2


# ----------------------------------------------------------------------
# Ollama retries
# ----------------------------------------------------------------------
def test_transient_ollama_failure_is_retried(monkeypatch):
    ollama = Ollama(monkeypatch, [httpx.ReadTimeout("slow"), {"match": True, "reason": "same award"}])
    verifier = LLM_Verifier()

    assert verifier.llm_check_pair(make_pair()) is True
    assert len(ollama.payloads) == 2
    assert verifier.last_reason == "same award"
    assert verifier.call_outcomes["request_failure"] == 0


def test_persistent_ollama_failure_counts_once_after_all_attempts(monkeypatch):
    ollama = Ollama(monkeypatch, [httpx.ConnectError("down")])
    verifier = LLM_Verifier()

    assert verifier.llm_check_pair(make_pair()) is None
    assert len(ollama.payloads) == match_markets.OLLAMA_ATTEMPTS
    assert verifier.call_outcomes["request_failure"] == 1


def test_retry_backoff_grows(monkeypatch):
    delays = []
    Ollama(monkeypatch, [httpx.ConnectError("down")])
    monkeypatch.setattr(match_markets, "_sleep", delays.append)
    LLM_Verifier().llm_check_pair(make_pair())

    assert delays == sorted(delays) and len(delays) == match_markets.OLLAMA_ATTEMPTS - 1


def test_stage1_reason_is_cleared_between_calls(monkeypatch):
    Ollama(monkeypatch, [{"match": True, "reason": "first"}, {"match": False}])
    verifier = LLM_Verifier()

    verifier.llm_check_pair(make_pair())
    assert verifier.last_reason == "first"
    verifier.llm_check_pair(make_pair())
    assert verifier.last_reason is None


# ----------------------------------------------------------------------
# Logging levels
# ----------------------------------------------------------------------
@pytest.mark.parametrize("level, low_shown, high_shown", [
    (LogLevel.OFF, False, False),
    (LogLevel.LOW, True, False),
    (LogLevel.HIGH, True, True),
])
def test_log_levels(capsys, level, low_shown, high_shown):
    log_module.set_level(level)
    log(LogLevel.LOW, "low message")
    log(LogLevel.HIGH, "high message")
    out = capsys.readouterr().out
    assert ("low message" in out) is low_shown
    assert ("high message" in out) is high_shown


def test_verdict_lines_only_appear_at_high(monkeypatch, capsys):
    Ollama(monkeypatch, [{"match": True, "reason": "r"}])
    log_module.set_level(LogLevel.LOW)
    LLM_Verifier().llm_check_pair(make_pair())
    assert "verdict=" not in capsys.readouterr().out

    log_module.set_level(LogLevel.HIGH)
    LLM_Verifier().llm_check_pair(make_pair())
    assert "verdict=True" in capsys.readouterr().out


@pytest.mark.parametrize("level, visible", [(LogLevel.LOW, True), (LogLevel.OFF, False)])
def test_failures_are_logged_unless_logging_is_off(monkeypatch, capsys, level, visible):
    Ollama(monkeypatch, ["garbage"])
    log_module.set_level(level)
    LLM_Verifier().llm_check_pair(make_pair())
    assert ("parse failure" in capsys.readouterr().out) is visible


# ----------------------------------------------------------------------
# Stage 2 prompt
# ----------------------------------------------------------------------
def test_rules_prompt_contains_every_piece_of_information():
    prompt = LLM_Verifier().build_rules_prompt(make_pair(), polymarket_first=True)

    assert "PM RULES: resolves Yes if Yamal" in prompt
    assert "KALSHI RULES: pays out if Lamine Yamal" in prompt
    assert "YES means: Lamine Yamal" in prompt
    assert "YES means: the title as written" in prompt
    assert "outcomes: Yes / No" in prompt
    assert "2026-12-31 23:59" not in prompt and "closes" not in prompt, (
        "platform close times are bookkeeping, not part of the bet; showing them invites false differences"
    )


def test_rules_prompt_order_swaps():
    verifier = LLM_Verifier()
    pm_first = verifier.build_rules_prompt(make_pair(), polymarket_first=True)
    k_first = verifier.build_rules_prompt(make_pair(), polymarket_first=False)

    assert pm_first.index("MARKET A (Polymarket)") < pm_first.index("MARKET B (Kalshi)")
    assert k_first.index("MARKET A (Kalshi)") < k_first.index("MARKET B (Polymarket)")


def test_rules_prompt_truncates_very_long_rules_and_marks_missing_ones():
    long_rules = "x" * (match_markets.RULES_CHAR_LIMIT + 500)
    prompt = LLM_Verifier().build_rules_prompt(make_pair(pm_rules=long_rules, k_rules=""), True)

    assert "[...truncated]" in prompt
    assert "x" * (match_markets.RULES_CHAR_LIMIT + 1) not in prompt
    assert "(not provided)" in prompt


def test_rules_prompt_asks_for_each_markets_condition_before_the_verdict():
    prompt = LLM_Verifier().build_rules_prompt(make_pair(), polymarket_first=True)
    assert prompt.index("a_yes_when") < prompt.index("b_yes_when") < prompt.index("differences") < prompt.index("same_resolution")


@pytest.mark.parametrize("deadline, expected", [
    (("by", "12-31-2026"), "last day included is 2026-12-31"),
    (("before", "01-01-2027"), "last day included is 2026-12-31"),
    (("after", "08-30-2026"), "window starts after 2026-08-30"),
])
def test_deadline_line_states_the_last_included_day(deadline, expected):
    assert expected in LLM_Verifier._deadline_line(deadline)


@pytest.mark.parametrize("deadline", [None, (None, "10-01-2026"), ("by", None), ("by", "13-45-2026")])
def test_deadline_line_is_omitted_when_the_deadline_is_missing_or_ambiguous(deadline):
    assert LLM_Verifier._deadline_line(deadline) == ""


def test_equivalent_deadlines_show_the_same_last_day_in_the_prompt():
    prompt = LLM_Verifier().build_rules_prompt(make_pair(**SAME_DAY), polymarket_first=True)
    assert prompt.count("last day included is 2026-12-31") == 2


# ----------------------------------------------------------------------
# Stage 2: both orderings must agree
# ----------------------------------------------------------------------
def test_stage2_passes_only_when_both_orders_agree(monkeypatch):
    ollama = Ollama(monkeypatch, [GOOD, GOOD])
    verifier = LLM_Verifier()
    pair = make_pair()

    assert verifier.verify_with_rules(pair) is True
    assert len(ollama.payloads) == 2
    assert verifier.call_outcomes["stage2_confirmed"] == 1
    assert pair.stage2_reasons == ["identical award", "identical award"]


def test_stage2_asks_in_both_orders_with_the_strict_prompt(monkeypatch):
    ollama = Ollama(monkeypatch, [GOOD, GOOD])
    LLM_Verifier().verify_with_rules(make_pair())

    first, second = ollama.payloads
    assert first["prompt"].index("MARKET A (Polymarket)") < first["prompt"].index("MARKET B (Kalshi)")
    assert second["prompt"].index("MARKET A (Kalshi)") < second["prompt"].index("MARKET B (Polymarket)")
    for payload in ollama.payloads:
        assert payload["system"] == match_markets.RULES_SYSTEM_PROMPT
        assert payload["format"] == "json"
        assert payload["options"] == {"num_ctx": 8192, "temperature": 0.0}


@pytest.mark.parametrize("replies", [
    [GOOD, answer(["different deadline"])],
    [answer(["different deadline"]), GOOD],
    [GOOD, answer([], same_resolution=True, yes_aligned=False, reason="opposite sides")],
    [GOOD, answer(["resolves on a different source"], same_resolution=True)],
])
def test_stage2_rejects_if_either_order_disagrees(monkeypatch, replies):
    Ollama(monkeypatch, replies)
    verifier = LLM_Verifier()

    assert verifier.verify_with_rules(make_pair()) is False
    assert verifier.call_outcomes["stage2_rejected"] == 1


@pytest.mark.parametrize("reply", [
    "not json",
    {"same_resolution": "true", "yes_aligned": True, "differences": [], "reason": "r"},
    {"same_resolution": True, "yes_aligned": True, "reason": "r"},
    {"same_resolution": True, "yes_aligned": True, "differences": "none", "reason": "r"},
    {"same_resolution": True, "yes_aligned": True, "differences": [], "reason": None},
])
def test_stage2_invalid_replies_give_no_verdict(monkeypatch, reply):
    Ollama(monkeypatch, [reply])
    verifier = LLM_Verifier()

    assert verifier.verify_with_rules(make_pair()) is None
    assert verifier.call_outcomes["stage2_invalid"] == 1
    assert verifier.call_outcomes["stage2_confirmed"] == 0


def test_stage2_request_failure_gives_no_verdict(monkeypatch):
    Ollama(monkeypatch, [httpx.ConnectError("down")])
    verifier = LLM_Verifier()

    assert verifier.verify_with_rules(make_pair()) is None
    assert verifier.call_outcomes["stage2_failed"] == 1


# ----------------------------------------------------------------------
# Stage 2: timing objections are set aside only when the title deadlines end on the same day
# ----------------------------------------------------------------------
def test_timing_objection_is_set_aside_when_the_title_deadlines_are_the_same_day(monkeypatch):
    objection = answer([timing()])
    assert verdict(monkeypatch, [objection, objection], **SAME_DAY) is True
    assert verdict(monkeypatch, [objection, GOOD], **SAME_DAY) is True, "one order is enough to be set aside"


@pytest.mark.parametrize("fields", [
    ONE_DAY_OFF,
    {"pm_deadline": (None, None), "k_deadline": (None, None)},
    {"pm_deadline": ("by", "12-31-2026"), "k_deadline": (None, None)},
])
def test_timing_objection_still_rejects_without_matching_title_deadlines(monkeypatch, fields):
    objection = answer([timing()])
    assert verdict(monkeypatch, [objection, objection], **fields) is False


def test_any_other_kind_of_objection_still_rejects_even_with_equal_deadlines(monkeypatch):
    for kind in ("subject", "threshold", "category", "yes_alignment", "other"):
        objection = answer([{"kind": kind, "detail": "a real difference"}])
        assert verdict(monkeypatch, [objection, objection], **SAME_DAY) is False, kind


def test_a_real_difference_next_to_a_timing_one_still_rejects(monkeypatch):
    objection = answer([timing(), {"kind": "category", "detail": "Math Arena vs overall"}])
    assert verdict(monkeypatch, [objection, objection], **SAME_DAY) is False


def test_listed_material_difference_wins_over_clean_flags(monkeypatch):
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


def test_unknown_missing_or_oddly_cased_kinds_are_normalised():
    assert norm([{"detail": "x"}, {"kind": None, "detail": "y"}]) == [("other", "x"), ("other", "y")]
    assert norm([{"kind": "TIMING", "detail": "d"}]) == [("timing", "d")]


@pytest.mark.parametrize("d1, d2, expected", [
    (("by", "12-31-2026"), ("before", "01-01-2027"), True),
    (("before", "12-31-2026"), ("before", "01-01-2027"), False),
    (("before", "09-02-2026"), ("after", "08-30-2026"), False),  # overlapping is not the same window
    (("by", None), ("by", "12-31-2026"), False),
])
def test_same_deadline_window_is_symmetric(d1, d2, expected):
    assert same_deadline_window(d1, d2) is expected
    assert same_deadline_window(d2, d1) is expected


# ----------------------------------------------------------------------
# Stage 2: the YES-alignment flag
# ----------------------------------------------------------------------
def test_an_unexplained_alignment_flag_does_not_reject_when_the_evidence_is_clean(monkeypatch):
    noisy = answer([timing()], yes_aligned=False)
    assert verdict(monkeypatch, [noisy, noisy], **SAME_DAY) is True


def test_alignment_flag_is_binding_when_the_yes_options_could_be_opposite_sides(monkeypatch):
    noisy = answer([{"kind": "risk", "detail": "different tie rules"}], yes_aligned=False)
    assert verdict(monkeypatch, [noisy, noisy], pm_yes_label="Lakers", k_yes_label="Celtics") is False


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
    ("The Lakers", "the", False),
])
def test_labels_disagree(pm_label, k_label, expected):
    assert LLM_Verifier._labels_disagree(make_pair(pm_yes_label=pm_label, k_yes_label=k_label)) is expected


def test_a_correctly_aligned_opposite_label_pair_still_passes(monkeypatch):
    assert verdict(monkeypatch, [GOOD, GOOD], pm_yes_label="Dodgers", k_yes_label="Los Angeles D") is True


# ----------------------------------------------------------------------
# Stage 2: noise the model produces is reclassified, real differences are not
# ----------------------------------------------------------------------
@pytest.mark.parametrize("detail", [
    "Market A does not specify Brendan Allen as the opponent while Market B specifies Brendan Allen.",
    "Market A does not mention the resolution source while Market B uses credible reporting.",
    "The opponent is not specified in Market A.",
    "Market B is silent on postponements.",
    "Market A doesn't state a tie-break.",
])
def test_one_market_staying_silent_is_fine_print_not_a_difference(detail):
    assert norm([{"kind": "subject", "detail": detail}]) == [("risk", detail)]


@pytest.mark.parametrize("detail", [
    "Market A does not require interaction while Market B requires a meeting.",
    "Market A resolves on any cessation while Market B requires an announcement.",
])
def test_a_real_difference_phrased_with_not_is_not_mistaken_for_silence(detail):
    assert norm([{"kind": "threshold", "detail": detail}])[0][0] == "threshold"


@pytest.mark.parametrize("kind", ["category", "threshold", "yes_alignment"])
def test_silence_about_a_category_or_number_stays_a_real_difference(kind):
    detail = "Market A does not specify a category while Market B specifies 'Math'."
    assert norm([{"kind": kind, "detail": detail}])[0][0] == kind


def test_silence_is_set_aside_so_the_pair_passes_but_the_math_arena_pair_does_not(monkeypatch):
    silent = answer([{"kind": "subject", "detail": "Market A does not specify the opponent while Market B does."}])
    assert verdict(monkeypatch, [GOOD, silent]) is True

    category = answer([{"kind": "category", "detail": "Market A does not specify a category while Market B specifies 'Math'."}])
    assert verdict(monkeypatch, [category, category], **SAME_DAY) is False


def test_specificity_nitpicks_about_names_are_wording():
    detail = "The markets differ in the specificity of the song title and artist name."
    assert norm([{"kind": "subject", "detail": detail}])[0][0] == "risk"


@pytest.mark.parametrize("detail", [
    "Market A resolves YES if released before Oct 16, 2026; Market B resolves YES if released by Oct 15, 2026.",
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


# ----------------------------------------------------------------------
# Stage 2: fine print (sources, tie-breaks, cancellations) is a note, not a reason to reject
# ----------------------------------------------------------------------
@pytest.mark.parametrize("kind", ["risk", "source", "resolution", "RISK"])
def test_fine_print_kinds_never_reject(monkeypatch, kind):
    note = answer([{"kind": kind, "detail": "different tie-break rules"}], same_resolution=True)
    assert verdict(monkeypatch, [note, note], **SAME_DAY) is True


def test_risk_kinds_are_not_relabelled_even_if_they_mention_dates():
    assert norm([{"kind": "risk", "detail": "Deadline is 11:59 PM ET on Oct 31"}], timing_settled=True)[0][0] == "risk"


@pytest.mark.parametrize("detail", [
    "The markets have different resolution rules for cancellation and postponement.",
    "Market A resolves 50-50 if the fight is canceled, Market B refunds.",
    "In case of multiple winners, Market A splits payouts and Market B picks the first alphabetically.",
    "Market A and Market B handle ties differently.",
    "Market A uses TradingView as the resolution source while Market B uses ICE Data.",
    "Different treatment of the case where no winner is declared.",
])
def test_fine_print_is_set_aside_whatever_label_the_model_gave_it(detail):
    for kind in ("threshold", "other", "yes_alignment", "subject"):
        assert norm([{"kind": kind, "detail": detail}])[0][0] == "risk", kind


@pytest.mark.parametrize("detail", [
    "Market A resolves on an announcement while Market B resolves if canceled.",
    "Market A requires exactly 25 bps; if the meeting is postponed Market B differs.",
    "Market A is the global list; ties are broken differently.",
    "Market A is about a different team; cancellation is handled the same.",
])
def test_fine_print_never_hides_a_real_difference_mentioned_alongside_it(detail):
    assert norm([{"kind": "threshold", "detail": detail}])[0][0] == "threshold"


def test_fine_print_does_not_save_a_pair_with_a_real_difference(monkeypatch):
    mixed = answer([
        {"kind": "risk", "detail": "different source"},
        {"kind": "category", "detail": "global vs US list"},
    ])
    assert verdict(monkeypatch, [mixed, mixed], **SAME_DAY) is False


def test_a_pair_whose_only_objection_is_fine_print_passes_and_lists_it(monkeypatch):
    note = answer([
        {"kind": "yes_alignment", "detail": "In case of multiple winners, the markets split payouts differently."},
        {"kind": "source", "detail": "ESPN vs Sleeper"},
    ])
    Ollama(monkeypatch, [note, note])
    pair = make_pair()

    assert LLM_Verifier().verify_with_rules(pair) is True
    assert pair.stage2_risks == ["In case of multiple winners, the markets split payouts differently.", "ESPN vs Sleeper"]


def test_a_pair_with_no_fine_print_has_no_risks(monkeypatch):
    Ollama(monkeypatch, [GOOD, GOOD])
    pair = make_pair()
    assert LLM_Verifier().verify_with_rules(pair) is True
    assert pair.stage2_risks == []


# ----------------------------------------------------------------------
# Verdict cache: storage
# ----------------------------------------------------------------------
def cache_at(tmp_path, name="verdicts.jsonl"):
    return verdict_cache.VerdictCache(str(tmp_path / name))


def put(cache, key, stage=1, verdict=True, reasons=(), **extra):
    cache.put(key, stage=stage, kalshi_id="K", polymarket_id="P", verdict=verdict, reasons=list(reasons), **extra)


def test_key_is_stable_and_sensitive_to_every_part():
    base = verdict_cache.make_key("stage1", {"prompt": "a", "system": "s"})
    assert base == verdict_cache.make_key("stage1", {"system": "s", "prompt": "a"}), "dict order must not matter"
    assert base != verdict_cache.make_key("stage1", {"prompt": "b", "system": "s"})
    assert base != verdict_cache.make_key("stage2", {"prompt": "a", "system": "s"})


def test_verdicts_survive_a_restart_and_can_be_filtered_by_stage(tmp_path):
    nested = verdict_cache.VerdictCache(str(tmp_path / "nested" / "dir" / "v.jsonl"))
    put(nested, "k1", stage=1, reasons=["same"])
    put(nested, "k2", stage=2, verdict=False, reasons=["a", "b"], details={"x": 1})

    reloaded = verdict_cache.VerdictCache(str(tmp_path / "nested" / "dir" / "v.jsonl"))
    assert len(reloaded) == 2
    assert reloaded.get("k1")["verdict"] is True and reloaded.get("k1")["reasons"] == ["same"]
    assert reloaded.get("k2")["verdict"] is False and reloaded.get("k2")["details"] == {"x": 1}
    assert [r["key"] for r in reloaded.records(stage=2)] == ["k2"]
    assert len(reloaded.records()) == 2


def test_unreadable_and_non_boolean_lines_are_skipped(tmp_path):
    path = tmp_path / "verdicts.jsonl"
    good = json.dumps({"key": "ok", "stage": 1, "verdict": True, "reasons": []})
    path.write_text("\n".join([
        good, "not json", '{"key": "nobool", "stage": 1, "verdict": "true"}', '{"stage": 1, "verdict": true}', "",
    ]))

    cache = verdict_cache.VerdictCache(str(path))
    assert len(cache) == 1 and cache.get("ok") is not None


def test_only_definitive_verdicts_are_stored_and_a_later_record_wins(tmp_path):
    cache = cache_at(tmp_path)
    for bad in (None, "true", 1):
        put(cache, "k", verdict=bad)
    assert len(cache) == 0 and not (tmp_path / "verdicts.jsonl").exists()

    put(cache, "k", verdict=True)
    put(cache, "k", verdict=False)
    assert cache_at(tmp_path).get("k")["verdict"] is False


def test_shared_cache_is_off_by_default_and_switchable(tmp_path):
    assert LLM_Verifier().cache is None

    verdict_cache.use(str(tmp_path / "v.jsonl"))
    assert LLM_Verifier().cache is not None
    assert LLM_Verifier(cache=None).cache is None, "an explicit None always means off"

    verdict_cache.use(None)
    assert LLM_Verifier().cache is None


# ----------------------------------------------------------------------
# Verdict cache: reuse and invalidation
# ----------------------------------------------------------------------
@pytest.mark.parametrize("verdict_value", [True, False])
def test_stage1_answer_is_reused_without_calling_ollama(monkeypatch, tmp_path, verdict_value):
    ollama = Ollama(monkeypatch, [{"match": verdict_value, "reason": "same award"}])
    assert LLM_Verifier(cache=cache_at(tmp_path)).llm_check_pair(make_pair()) is verdict_value

    second = LLM_Verifier(cache=cache_at(tmp_path))  # fresh load from disk
    assert second.llm_check_pair(make_pair()) is verdict_value
    assert len(ollama.payloads) == 1, "no second model call"
    assert second.last_reason == "same award"
    assert second.cache_hits["stage1"] == 1
    assert sum(second.call_outcomes.values()) == 0, "cache hits are not LLM calls"


@pytest.mark.parametrize("reply", [{"match": "true", "reason": "r"}, "garbage", httpx.ConnectError("down")])
def test_stage1_failures_and_invalid_replies_are_never_cached(monkeypatch, tmp_path, reply):
    ollama = Ollama(monkeypatch, [reply])
    verifier = LLM_Verifier(cache=cache_at(tmp_path))

    assert verifier.llm_check_pair(make_pair()) is None
    assert len(verifier.cache) == 0
    verifier.llm_check_pair(make_pair())
    assert len(ollama.payloads) >= 2, "the pair is asked again, not served from the cache"


@pytest.mark.parametrize("attr, value", [
    ("VERIFIER_SYSTEM_PROMPT", "a different set of rules"),
    ("OLLAMA_MODEL", "some-other-model"),
])
def test_changing_the_stage1_prompt_or_model_invalidates_the_verdict(monkeypatch, tmp_path, attr, value):
    ollama = Ollama(monkeypatch, [{"match": True, "reason": "r"}])
    LLM_Verifier(cache=cache_at(tmp_path)).llm_check_pair(make_pair())

    monkeypatch.setattr(match_markets, attr, value)
    fresh = LLM_Verifier(cache=cache_at(tmp_path))
    fresh.llm_check_pair(make_pair())

    assert len(ollama.payloads) == 2
    assert fresh.cache_hits["stage1"] == 0


def test_changing_the_questions_or_labels_invalidates_the_verdict(monkeypatch, tmp_path):
    ollama = Ollama(monkeypatch, [{"match": True, "reason": "r"}])
    verifier = LLM_Verifier(cache=cache_at(tmp_path))

    verifier.llm_check_pair(make_pair())
    verifier.llm_check_pair(make_pair(kalshi_question="A different question entirely"))
    verifier.llm_check_pair(make_pair(k_yes_label="Someone Else"))

    assert len(ollama.payloads) == 3


def test_has_cached_stage1_reflects_the_store(monkeypatch, tmp_path):
    Ollama(monkeypatch, [{"match": True, "reason": "r"}])
    verifier = LLM_Verifier(cache=cache_at(tmp_path))

    assert verifier.has_cached_stage1(make_pair()) is False
    verifier.llm_check_pair(make_pair())
    assert verifier.has_cached_stage1(make_pair()) is True
    assert LLM_Verifier(cache=None).has_cached_stage1(make_pair()) is False


def test_stage2_verdict_and_reasons_are_reused(monkeypatch, tmp_path):
    ollama = Ollama(monkeypatch, [GOOD, GOOD])
    assert LLM_Verifier(cache=cache_at(tmp_path)).verify_with_rules(make_pair()) is True
    assert len(ollama.payloads) == 2

    second = LLM_Verifier(cache=cache_at(tmp_path))
    pair = make_pair()
    assert second.verify_with_rules(pair) is True
    assert len(ollama.payloads) == 2, "no further model calls"
    assert pair.stage2_reasons == ["identical award", "identical award"]
    assert second.cache_hits["stage2"] == 1


def test_stage2_rejections_are_cached_with_the_kind_of_each_difference(monkeypatch, tmp_path):
    bad = answer([timing(), {"kind": "category", "detail": "Math Arena vs overall"}])
    ollama = Ollama(monkeypatch, [GOOD, bad])
    assert LLM_Verifier(cache=cache_at(tmp_path)).verify_with_rules(make_pair()) is False

    reloaded = cache_at(tmp_path)
    record = reloaded.records(stage=2)[0]
    assert record["verdict"] is False
    assert record["details"]["differences"] == [[], ["timing: windows differ by one day", "category: Math Arena vs overall"]]
    assert record["details"]["kalshi_question"] and record["details"]["polymarket_question"]

    assert LLM_Verifier(cache=reloaded).verify_with_rules(make_pair()) is False
    assert len(ollama.payloads) == 2


def test_stage2_incomplete_checks_are_not_cached(monkeypatch, tmp_path):
    Ollama(monkeypatch, ["garbage"])
    verifier = LLM_Verifier(cache=cache_at(tmp_path))

    assert verifier.verify_with_rules(make_pair()) is None
    assert len(verifier.cache) == 0


@pytest.mark.parametrize("change", ["prompt", "rules"])
def test_changing_the_stage2_prompt_or_rules_text_invalidates_the_verdict(monkeypatch, tmp_path, change):
    ollama = Ollama(monkeypatch, [GOOD, GOOD])
    LLM_Verifier(cache=cache_at(tmp_path)).verify_with_rules(make_pair())
    assert len(ollama.payloads) == 2

    fields = {}
    if change == "prompt":
        monkeypatch.setattr(match_markets, "RULES_SYSTEM_PROMPT", "stricter rules")
    else:
        fields = {"pm_rules": "Completely different rules."}
    LLM_Verifier(cache=cache_at(tmp_path)).verify_with_rules(make_pair(**fields))

    assert len(ollama.payloads) == 4
