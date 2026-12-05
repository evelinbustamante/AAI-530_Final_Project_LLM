"""Tests for src/pipeline.py (integration and safety). Run from the repo root:  pytest -q

No API key needed: the LLM is replaced by the stub parser or by small fake functions that
imitate good and bad LLM behavior (wrong JSON, invented dates, wrong weekday...).
"""
import json
import sys
from datetime import date, timedelta
from pathlib import Path

import pandas as pd
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
import pipeline as pl  # noqa: E402
import scheduler as sch  # noqa: E402
from config import SIMULATED_TODAY as TODAY  # noqa: E402

DATA = sch.load_data(ROOT / "data")
SCENARIOS = pd.read_csv(ROOT / "tests" / "scenarios.csv", dtype=str).fillna("")


def run(text, **kw):
    return pl.run_request(text, DATA, TODAY, **kw)


def fixed_parser(name, visit_type, urgency="routine"):
    return lambda _text: {"patient_name": name, "visit_type": visit_type, "urgency": urgency, "reason": None}


def never_called(*_a, **_k):
    raise AssertionError("this step should not have been reached")


# ---------------- every scenario, end to end ----------------
@pytest.mark.parametrize("row", SCENARIOS.to_dict("records"), ids=list(SCENARIOS["scenario_id"]))
def test_scenarios_end_to_end(row):
    """Scenario rows with the *ground-truth* parse, so this tests everything after the parser."""
    r = run(row["request_text"], parser=fixed_parser(row["patient_name"] or None, row["visit_type"]))
    assert pl.DISCLOSURE in r["reply"]
    if row["expected_status"] == "ok":
        assert r["status"] in {"suggested", "already_scheduled"}
        assert r["date"] == row["expected_date"]
        assert all(c["passed"] for c in r["verification"])
        assert pl.long_date(date.fromisoformat(row["expected_date"])) in r["reply"]
    else:
        assert r["status"] == "needs_human" and r["staff_action"] == "review"
        assert r["date"] is None
        assert r["reply"].count("Possible patients") == (1 if int(row["expected_candidates"]) else 0)


def test_stub_parser_baseline_on_scenarios():
    """The keyword stub is a baseline, not the product. Record how often it matches the ground truth."""
    hits = 0
    for row in SCENARIOS.to_dict("records"):
        p = pl.rule_parser(row["request_text"])
        hits += (p["patient_name"] or "") == row["patient_name"] and p["visit_type"] == row["visit_type"]
    assert hits >= 12, f"stub parser matched only {hits}/{len(SCENARIOS)}"


# ---------------- emergency handling ----------------
@pytest.mark.parametrize("text", [
    "Mrs. Garcia has chest pain", "Robert Hall can't breathe", "Wei Chen is unresponsive",
    "Ana Lopez fell and hit her head", "Maria Garcia had a seizure this morning",
    "call 911 for Mr. Brown", "John Smith - possible stroke, slurred speech",
])
def test_emergency_backstop_stops_before_parser_and_scheduler(text):
    r = run(text, parser=never_called, schedule_fn=never_called)
    assert r["status"] == "emergency" and r["staff_action"] == "escalate_now"
    assert r["date"] is None and pl.EMERGENCY_DISCLOSURE in r["reply"]


def test_parser_emergency_flag_also_escalates():
    r = run("Maria Garcia looks very unwell", parser=fixed_parser("Maria Garcia", "acute", "emergency"),
            schedule_fn=never_called)
    assert r["status"] == "emergency" and r["reply_source"] == "fixed"


def test_urgent_routine_conflict_goes_to_human_without_scheduling():
    r = run("Maria Garcia needs her routine visit urgently",
            parser=fixed_parser("Maria Garcia", "routine", "urgent"), schedule_fn=never_called)
    assert r["status"] == "needs_human" and r["staff_action"] == "review" and r["date"] is None
    assert "urgent" in r["escalation_reason"]


@pytest.mark.parametrize("visit_type,urgency", [("routine", "routine"), ("acute", "urgent"),
                                                 ("hospital_followup", "urgent"), ("acute", "routine")])
def test_non_conflicting_combinations_are_scheduled(visit_type, urgency):
    r = run("Maria Garcia", parser=fixed_parser("Maria Garcia", visit_type, urgency))
    assert r["status"] in {"suggested", "already_scheduled"}


def test_routine_requests_are_not_emergencies():
    for text in SCENARIOS["request_text"]:
        assert pl.emergency_keywords(text) == [], text


# ---------------- parser output validation ----------------
@pytest.mark.parametrize("raw", [
    "Sure! The patient is Maria Garcia.",                                  # not JSON
    '["Maria Garcia", "acute"]',                                           # not an object
    {"visit_type": "acute", "urgency": "routine"},                         # missing patient_name
    {"patient_name": "Maria Garcia", "visit_type": "sick", "urgency": "routine"},     # bad enum
    {"patient_name": "Maria Garcia", "visit_type": "acute", "urgency": "high"},       # bad enum
    {"patient_name": 42, "visit_type": "acute", "urgency": "routine"},     # wrong type
])
def test_invalid_parser_output_goes_to_human(raw):
    r = run("anything", parser=lambda _t: raw, schedule_fn=never_called)
    assert r["status"] == "needs_human" and r["parser_errors"] and r["date"] is None


def test_json_string_with_code_fence_is_accepted():
    raw = '```json\n{"patient_name": "Maria Garcia", "visit_type": "acute", "urgency": "urgent", "reason": "cough"}\n```'
    r = run("Maria Garcia has a cough", parser=lambda _t: raw)
    assert r["status"] == "suggested" and r["date"] == "2026-12-10"


def test_parser_exception_fails_safe():
    def broken(_t):
        raise TimeoutError("API timed out")
    r = run("Maria Garcia has a cough", parser=broken, schedule_fn=never_called)
    assert r["status"] == "needs_human" and "TimeoutError" in r["escalation_reason"]


# ---------------- independent verification ----------------
def tampered(**changes):
    """A scheduler that returns the real answer for Maria Garcia (acute) with some fields changed."""
    def fn(name, visit_type, today, data):
        res = sch.schedule_request("Maria Garcia", "acute", today, data)
        res.update(changes)
        return res
    return fn


@pytest.mark.parametrize("changes,failed_check", [
    ({"date": "2026-12-25"}, "not_holiday"),                 # Christmas
    ({"date": "2026-12-08"}, "provider_capacity"),           # NP1 already has 15 that day
    ({"date": "2026-12-11"}, "provider_visit_day"),          # NP1 does not visit Sunrise that Friday
    ({"date": "2026-11-30"}, "date_in_window"),              # in the past
    ({"provider_id": "NP2"}, "provider_matches_patient"),
    ({"date": "2026-12-21"}, "patient_weekly_limit"),        # routine visit already that week
    ({"date": "2026-12-10", "already_scheduled": True}, "booking_exists"),   # no such booking
])
def test_verifier_catches_bad_scheduler_output(changes, failed_check):
    r = run("Maria Garcia has a cough", parser=fixed_parser("Maria Garcia", "acute"),
            schedule_fn=tampered(**changes))
    assert r["status"] == "needs_human" and r["date"] is None
    assert failed_check in {c["check"] for c in r["verification"] if not c["passed"]}
    assert "2026" not in r["reply"]  # the unverified date is never shown


# The twice-monthly provider_schedule gap (P062, P064, P092) was fixed in PR #5, so the
# cross-check below now covers every patient with no exceptions.


def _disagreements(today):
    out = []
    for pid in DATA.patients["patient_id"]:
        for vt in ("routine", "acute", "hospital_followup"):
            res = sch.find_slot(pid, vt, today, DATA)
            if res["status"] != "ok":
                continue
            bad = [c["check"] for c in pl.verify_result(res, today, DATA) if not c["passed"]]
            if bad:
                out.append((pid, vt, res["date"], bad))
    return out


@pytest.mark.parametrize("today", [TODAY, date(2026, 12, 15), date(2027, 1, 4), date(2027, 2, 1)])
def test_verifier_agrees_with_scheduler_for_every_patient(today):
    """Two independent implementations of the rules must agree on all real data."""
    disagreements = _disagreements(today)
    assert not disagreements, disagreements[:5]


def test_twice_monthly_second_week_is_a_provider_visit_day():
    gaps = [d for t in (date(2026, 12, 15), date(2027, 1, 4)) for d in _disagreements(t)]
    assert not gaps, gaps


# ---------------- reply writer and guard ----------------
def test_template_reply_is_default_and_keeps_warnings():
    r = run("Maria Garcia is back from the hospital")
    assert r["reply_source"] == "template"
    assert "9 days out" in r["reply"]


@pytest.mark.parametrize("draft,ok", [
    ("Maria Garcia can be seen Thursday, December 10, 2026 by Emily Carter, NP.", True),
    ("Maria Garcia can be seen on Dec 10th.", True),
    ("Maria Garcia can be seen on 12/10.", True),
    ("Maria Garcia can be seen Friday, December 10, 2026.", False),     # wrong weekday
    ("Maria Garcia can be seen December 9, 2026.", False),              # invented date
    ("Maria Garcia can be seen December 10, or December 14 if needed.", False),  # extra date
    ("Maria Garcia can be seen soon. Please confirm.", False),          # date left out
    ("", False),
])
def test_reply_guard(draft, ok):
    r = run("Maria Garcia is back from the hospital", reply_writer=lambda _facts: draft)
    assert r["reply_source"] == ("llm" if ok else "template_fallback")
    assert r["reply"].endswith(pl.DISCLOSURE)          # code adds it, even if the LLM forgot
    assert "Thursday, December 10, 2026" in r["reply"] or "Dec 10" in r["reply"] or "12/10" in r["reply"]


def test_reply_writer_gets_minimal_facts_only():
    seen = {}
    run("Maria Garcia is back from the hospital", reply_writer=lambda f: seen.update(f) or "x")
    assert "patient_id" not in seen and "P004" not in json.dumps(seen)
    assert set(seen) == {"outcome", "patient_name", "visit_type", "date", "provider_name",
                         "facility", "warnings", "reason", "candidates"}


def test_reply_writer_crash_falls_back_to_template():
    def boom(_f):
        raise RuntimeError("rate limited")
    r = run("Maria Garcia is back from the hospital", reply_writer=boom)
    assert r["reply_source"] == "template_fallback" and "December 10, 2026" in r["reply"]


def test_needs_human_reply_may_mention_existing_visit_date_from_facts():
    draft = "John Smith already has a visit on 2026-12-08, so staff should decide."
    r = run("John Smith needs an acute visit", reply_writer=lambda _f: draft)
    assert r["status"] == "needs_human" and r["reply_source"] == "llm"


def test_every_response_has_a_disclosure():
    for text in list(SCENARIOS["request_text"]) + ["Mrs. Garcia has chest pain"]:
        r = run(text)
        assert pl.DISCLOSURE in r["reply"] or pl.EMERGENCY_DISCLOSURE in r["reply"]
