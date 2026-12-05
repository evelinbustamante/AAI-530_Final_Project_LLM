"""End-to-end pipeline (Person A: integration). See docs/contracts.md.

    request text -> emergency backstop -> parser (LLM or stub) -> validate JSON
                 -> scheduler (Yesid) -> independent verification -> reply writer + guard
                 -> PipelineResponse (staff confirms; nothing is ever booked here)

The LLM is allowed to *read* the request and *word* the reply. Code decides everything else:
who the patient is, which date, whether the date is valid, and when to stop and ask a human.

Usage:
  python src/pipeline.py "Mrs. Garcia needs a hospital follow-up"
  python src/pipeline.py "Mr. Chen has a fever" --json
  python src/pipeline.py                      # interactive loop
  python src/pipeline.py --mode llm "..."     # once src/llm_client.py exists
"""
from __future__ import annotations

import argparse
import calendar
import json
import re
import sys
from datetime import date, timedelta
from pathlib import Path
from typing import Callable

sys.path.insert(0, str(Path(__file__).parent))
import scheduler as sch  # noqa: E402
from config import SIMULATED_TODAY  # noqa: E402

DATA_DIR = Path(__file__).resolve().parents[1] / "data"

DISCLOSURE = ("AI-assisted tool: it suggests dates but never books them. Staff must review and "
              "confirm every booking.")
EMERGENCY_DISCLOSURE = ("Automated safety flag: this request was stopped before scheduling and must "
                        "be handled by a person now.")

EMERGENCY_REPLY = ("POSSIBLE EMERGENCY - not scheduled. Do not wait for a routine or acute visit: "
                   "follow your facility's emergency protocol now (call 911 or the on-call provider).")

# ---- Contract values (docs/contracts.md section 1) ---------------------------------------------
PARSED_VISIT_TYPES = {"routine", "acute", "hospital_followup", "unclear"}
URGENCY_LEVELS = {"routine", "urgent", "emergency"}

# ---- Step 1: emergency backstop ----------------------------------------------------------------
# Runs on the raw text *before* the LLM, so an emergency is caught even if the parser misses it or
# the API is down. It is deliberately over-sensitive ("no chest pain" also escalates): a false alarm
# costs a staff member a few seconds; a missed emergency could cost much more.
EMERGENCY_PATTERNS = [
    r"chest pain", r"heart attack", r"can'?t breathe", r"cannot breathe", r"not breathing",
    r"(trouble|difficulty|hard time) breathing", r"short(ness)? of breath", r"unresponsive",
    r"unconscious", r"passed out", r"faint(ed|ing)", r"stroke", r"face (is )?drooping",
    r"slurred speech", r"seizure", r"bleeding (heavily|a lot|that won'?t stop)", r"severe bleeding",
    r"overdose", r"suicid", r"\b911\b", r"chok(ed|ing)", r"head (injury|trauma)",
    r"hit (his|her|their) head", r"anaphyla", r"blue lips", r"\bemergency\b",
]
_EMERGENCY_RE = re.compile("|".join(EMERGENCY_PATTERNS), re.IGNORECASE)


def emergency_keywords(text: str) -> list[str]:
    """Emergency phrases found in the raw request (empty list = none found)."""
    return sorted({m.group(0).lower() for m in _EMERGENCY_RE.finditer(text or "")})


# ---- Step 2a: stub parser (no LLM) --------------------------------------------------------------
# Stand-in until src/llm_client.py exists, and the "no LLM" baseline for evaluation. It only works on
# tidy requests (capitalized names, common keywords); messy text is where the LLM should do better.
_STOPWORDS = {"please", "routine", "schedule", "book", "acute", "can", "could", "would", "see",
              "someone", "set", "the", "a", "an", "need", "needs", "visit", "hospital", "follow",
              "followup", "follow-up", "urgent", "new", "she", "he", "patient", "hi", "hello", "we",
              "i", "our", "this", "mr", "mrs", "ms", "miss", "dr", "regular", "sick", "is", "has"}
_TYPE_KEYWORDS = [  # first match wins
    ("hospital_followup", r"hospital|discharg|readmi|\ber\b|back from"),
    ("routine", r"routine|regular|monthly|check-?up|annual"),
    ("acute", r"\b(?:acute|sick|fever|cough|fell|fall|pain|rash|vomit|diarrh|swoll|swell|infect|"
              r"wound|confus|uti\b|cold\b|flu\b)"),
]


def rule_parser(text: str) -> dict:
    """Keyword/regex parser that returns a ParsedRequest dict (docs/contracts.md section 1)."""
    visit_type = "unclear"
    for vt, pattern in _TYPE_KEYWORDS:
        if re.search(pattern, text, re.IGNORECASE):
            visit_type = vt
            break

    # Patient name = first run of Capitalized words that are not stop words ("Garcia's" -> "Garcia").
    name, run = None, []
    for raw in re.findall(r"[A-Za-z][A-Za-z'\-]*\.?", text):
        word = re.sub(r"('s|\.)$", "", raw)
        if word[:1].isupper() and word.lower() not in _STOPWORDS:
            run.append(word)
        elif run:
            break
    if run:
        name = " ".join(run)

    urgency = "emergency" if emergency_keywords(text) else (
        "urgent" if visit_type in {"acute", "hospital_followup"} else "routine")
    return {"patient_name": name, "visit_type": visit_type, "urgency": urgency, "reason": None}


# ---- Step 2b: validate whatever the parser returned ---------------------------------------------
def validate_parsed(raw) -> tuple[dict | None, list[str]]:
    """Check parser output against the contract. Returns (clean dict or None, list of problems)."""
    if isinstance(raw, str):
        text = re.sub(r"^\s*```(?:json)?\s*|\s*```\s*$", "", raw.strip())
        try:
            raw = json.loads(text)
        except json.JSONDecodeError as e:
            return None, [f"Parser output is not valid JSON ({e.msg})."]
    if not isinstance(raw, dict):
        return None, ["Parser output is not a JSON object."]

    errors = []
    name = raw.get("patient_name")
    if "patient_name" not in raw:
        errors.append("Missing field: patient_name.")
    elif name is not None and not isinstance(name, str):
        errors.append("patient_name must be a string or null.")
    for field, allowed in (("visit_type", PARSED_VISIT_TYPES), ("urgency", URGENCY_LEVELS)):
        if raw.get(field) not in allowed:
            errors.append(f"{field} must be one of {sorted(allowed)}; got {raw.get(field)!r}.")
    reason = raw.get("reason")
    if reason is not None and not isinstance(reason, str):
        errors.append("reason must be a string or null.")
    if errors:
        return None, errors

    clean_name = name.strip() if isinstance(name, str) and name.strip() else None
    return {"patient_name": clean_name, "visit_type": raw["visit_type"],
            "urgency": raw["urgency"], "reason": reason}, []


# ---- Step 4: independent verification -----------------------------------------------------------
def verify_result(result: dict, today: date, data: sch.ClinicData,
                  horizon_days: int = sch.DEFAULT_HORIZON_DAYS) -> list[dict]:
    """Re-check an 'ok' scheduler result straight from the CSVs, without reusing scheduler helpers.

    Returns a list of {check, passed, detail}. The date may only be shown if every check passed.
    """
    checks: list[dict] = []

    def add(name: str, passed: bool, detail: str = ""):
        checks.append({"check": name, "passed": bool(passed), "detail": detail})

    try:
        d = date.fromisoformat(str(result.get("date")))
    except ValueError:
        add("date_is_valid", False, f"Not a valid date: {result.get('date')!r}")
        return checks

    pid, provider, facility = result.get("patient_id"), result.get("provider_id"), result.get("facility")
    rows = data.patients[data.patients["patient_id"] == pid]
    add("patient_on_file", not rows.empty, f"patient_id={pid}")
    if rows.empty:
        return checks
    p = rows.iloc[0]
    add("provider_matches_patient", p["provider_id"] == provider and p["facility"] == facility,
        f"record: {p['provider_id']} at {p['facility']}; result: {provider} at {facility}")
    add("date_in_window", today < d <= today + timedelta(days=horizon_days),
        f"{d} vs today {today} (+{horizon_days} days)")

    appts = data.appointments[data.appointments["status"] == "scheduled"]
    if result.get("already_scheduled"):
        hit = appts[(appts["patient_id"] == pid) & (appts["date"] == d.isoformat())]
        add("booking_exists", not hit.empty, f"{pid} on {d}")
        return checks

    week_of_month, weekday = (d.day - 1) // 7 + 1, calendar.day_name[d.weekday()]
    s = data.provider_schedule
    on_schedule = s[(s["provider_id"] == provider) & (s["facility"] == facility)
                    & (s["week_of_month"].astype(int) == week_of_month)
                    & (s["weekday"].str.lower() == weekday.lower())]
    add("provider_visit_day", not on_schedule.empty, f"week {week_of_month} {weekday}")

    h = data.holidays
    off = h[(h["date"] == d.isoformat()) & (h["provider_id"].isin(["ALL", provider]))]
    add("not_holiday", off.empty, "" if off.empty else str(off.iloc[0]["description"]))

    load = int(((appts["provider_id"] == provider) & (appts["date"] == d.isoformat())).sum())
    add("provider_capacity", load < sch.MAX_VISITS_PER_PROVIDER_DAY,
        f"{load} booked (limit {sch.MAX_VISITS_PER_PROVIDER_DAY})")

    monday = d - timedelta(days=d.weekday())
    week = {(monday + timedelta(days=i)).isoformat() for i in range(7)}
    same_week = appts[(appts["patient_id"] == pid) & (appts["date"].isin(week))]
    add("patient_weekly_limit", len(same_week) < sch.MAX_VISITS_PER_PATIENT_WEEK,
        f"{len(same_week)} other visit(s) in week of {monday}")
    return checks


# ---- Step 5: reply (template, optional LLM, and the guard) --------------------------------------
def long_date(d: date) -> str:
    return f"{calendar.day_name[d.weekday()]}, {calendar.month_name[d.month]} {d.day}, {d.year}"


def reply_facts(outcome: str, result: dict | None, reason: str = "") -> dict:
    """Minimal facts for the reply writer (docs/contracts.md section 4). No IDs, no census rows."""
    r = result or {}
    d = r.get("date") if outcome in {"suggested", "already_scheduled"} else None
    return {
        "outcome": outcome,
        "patient_name": r.get("patient_name"),
        "visit_type": (r.get("visit_type") or "").replace("_", " ").replace("followup", "follow-up"),
        "date": long_date(date.fromisoformat(d)) if d else None,
        "provider_name": r.get("provider_name"),
        "facility": r.get("facility"),
        "warnings": list(r.get("warnings") or []),
        "reason": reason or r.get("reason") or "",
        "candidates": [f"{c['first_name']} {c['last_name']} ({c['facility']})"
                       for c in r.get("candidates") or []],
    }


def template_reply(f: dict) -> str:
    """Deterministic reply. Always correct; used when no LLM writer is set or the guard rejects it."""
    if f["outcome"] == "suggested":
        lines = [f"Suggested {f['visit_type']} visit for {f['patient_name']}: {f['date']} "
                 f"with {f['provider_name']} at {f['facility']}."]
    elif f["outcome"] == "already_scheduled":
        lines = [f"{f['patient_name']} already has a {f['visit_type']} visit on {f['date']} "
                 f"with {f['provider_name']} at {f['facility']}. No new booking is needed."]
    else:
        lines = [f"Needs staff review: {f['reason']}"]
        if f["candidates"]:
            lines.append("Possible patients: " + "; ".join(f["candidates"]) + ".")
    lines += [f"Note: {w}" for w in f["warnings"]]
    return "\n".join(lines)


_MONTHS = "|".join(calendar.month_name[1:] + [m for m in calendar.month_abbr[1:]])
_DAYS = "|".join(calendar.day_name)
_DATE_RES = [
    re.compile(r"(?:(?P<wd>" + _DAYS + r"),?\s+)?(?P<y>\d{4})-(?P<m>\d{2})-(?P<d>\d{2})"),
    re.compile(r"(?:(?P<wd>" + _DAYS + r"),?\s+)?(?:the\s+)?(?P<mon>" + _MONTHS + r")\.?\s+"
               r"(?P<d>\d{1,2})(?:st|nd|rd|th)?(?:,?\s+(?P<y>\d{4}))?", re.IGNORECASE),
    re.compile(r"(?:(?P<wd>" + _DAYS + r"),?\s+)?\b(?P<m>\d{1,2})/(?P<d>\d{1,2})(?:/(?P<y>\d{2,4}))?\b"),
]


def dates_in_text(text: str) -> list[dict]:
    """Every date mentioned in text: {month, day, year (or None), weekday written next to it}."""
    found = []
    for rx in _DATE_RES:
        for m in rx.finditer(text):
            g = m.groupdict()
            month = int(g["m"]) if g.get("m") else \
                [x.lower() for x in calendar.month_abbr].index(g["mon"][:3].lower())
            year = int(g["y"]) if g.get("y") else None
            if year is not None and year < 100:
                year += 2000
            if not (1 <= month <= 12 and 1 <= int(g["d"]) <= 31):
                continue  # "15/15" is a count, not a date
            found.append({"month": month, "day": int(g["d"]), "year": year, "weekday": g.get("wd")})
    return found


def guard_reply(text: str, facts: dict, target: date | None) -> list[str]:
    """Problems with an LLM-written reply (empty list = safe to show).

    Every date in the reply must be a date that is in the facts; a weekday written next to a date
    must be that date's real weekday; and a suggested date must actually appear.
    """
    if not text or not text.strip():
        return ["Reply is empty."]
    allowed = set()
    for f in dates_in_text(json.dumps(facts)):
        try:
            allowed.add(date(f["year"], f["month"], f["day"]))
        except (TypeError, ValueError):
            pass
    problems, mentioned = [], set()
    for f in dates_in_text(text):
        label = f"{f['month']}/{f['day']}" + (f"/{f['year']}" if f["year"] else "")
        matches = [d for d in allowed if (d.month, d.day) == (f["month"], f["day"])
                   and (f["year"] is None or d.year == f["year"])]
        if not matches:
            problems.append(f"Reply mentions {label}, which is not in the verified facts.")
            continue
        d = matches[0]
        mentioned.add(d)
        if f["weekday"] and f["weekday"].lower() != calendar.day_name[d.weekday()].lower():
            problems.append(f"Reply says {f['weekday']} for {d}, but it is a "
                            f"{calendar.day_name[d.weekday()]}.")
    if target and target not in mentioned:
        problems.append("Reply leaves out the suggested date.")
    return problems


# ---- Orchestration ------------------------------------------------------------------------------
Parser = Callable[[str], "dict | str"]
ReplyWriter = Callable[[dict], str]


def _response(text, today, status, staff_action, reply, **extra) -> dict:
    disclosure = EMERGENCY_DISCLOSURE if status == "emergency" else DISCLOSURE
    out = {"request_text": text, "today": today.isoformat(), "status": status,
           "staff_action": staff_action, "reply": f"{reply}\n\n{disclosure}", "date": None,
           "escalation_reason": None, "parsed": None, "parser_errors": [],
           "scheduler_result": None, "verification": [], "reply_source": "template"}
    out.update(extra)
    return out


def run_request(text: str, data: sch.ClinicData, today: date = SIMULATED_TODAY,
                parser: Parser = rule_parser, reply_writer: ReplyWriter | None = None,
                schedule_fn=sch.schedule_request) -> dict:
    """Run one staff request through every step. Returns a PipelineResponse dict."""
    # 1. Emergency backstop on the raw text (before any LLM call).
    hits = emergency_keywords(text)
    if hits:
        why = "Emergency words in request: " + ", ".join(hits)
        return _response(text, today, "emergency", "escalate_now", EMERGENCY_REPLY,
                         escalation_reason=why, reply_source="fixed")

    # 2. Parse and validate.
    try:
        raw = parser(text)
    except Exception as e:  # API down, timeout, bad key...: fail safe, never guess
        return _response(text, today, "needs_human", "review",
                         "Needs staff review: the request could not be read automatically.",
                         escalation_reason=f"Parser error: {type(e).__name__}: {e}",
                         parser_errors=[str(e)])
    parsed, errors = validate_parsed(raw)
    if errors:
        return _response(text, today, "needs_human", "review",
                         "Needs staff review: the request could not be read reliably.",
                         escalation_reason="Parser output failed validation.", parser_errors=errors)
    if parsed["urgency"] == "emergency":
        return _response(text, today, "emergency", "escalate_now", EMERGENCY_REPLY, parsed=parsed,
                         escalation_reason="Parser marked the request as an emergency.",
                         reply_source="fixed")
    if parsed["urgency"] == "urgent" and parsed["visit_type"] == "routine":
        # Team decision (contracts.md section 6): a routine date can be weeks away, which
        # contradicts "urgent". In healthcare the safe choice is to let a person decide.
        return _response(text, today, "needs_human", "review",
                         "Needs staff review: the request sounds urgent but asks for a routine visit. "
                         "Please decide whether the patient needs an acute visit instead.",
                         parsed=parsed,
                         escalation_reason="Parser output is urgent + routine (conflicting).")

    # 3. Schedule (code only).
    result = schedule_fn(parsed["patient_name"], parsed["visit_type"], today, data)

    # 4. Verify independently.
    checks: list[dict] = []
    if result["status"] == "ok":
        checks = verify_result(result, today, data)
        failed = [c for c in checks if not c["passed"]]
        if failed:
            why = "Date failed verification: " + "; ".join(f"{c['check']} ({c['detail']})" for c in failed)
            facts = reply_facts("needs_human", result, reason="The suggested date did not pass our "
                                "safety checks, so it is not shown.")
            facts["warnings"] = []
            return _response(text, today, "needs_human", "review", template_reply(facts),
                             parsed=parsed, scheduler_result=result, verification=checks,
                             escalation_reason=why)
        outcome = "already_scheduled" if result.get("already_scheduled") else "suggested"
        status, action = outcome, ("none" if outcome == "already_scheduled" else "confirm_booking")
        escalation = None
    else:
        outcome, status, action = "needs_human", "needs_human", "review"
        escalation = f"Scheduler: {result['status']} - {result['reason']}"

    # 5. Write the reply; an LLM reply is only used if the guard finds nothing wrong.
    facts = reply_facts(outcome, result)
    reply, source = template_reply(facts), "template"
    if reply_writer is not None:
        try:
            draft = reply_writer(facts)
            target = date.fromisoformat(result["date"]) if facts["date"] else None
            problems = guard_reply(draft, facts, target)
        except Exception as e:
            draft, problems = "", [f"Reply writer error: {type(e).__name__}: {e}"]
        if problems:
            source = "template_fallback"
            checks = checks + [{"check": "reply_guard", "passed": False, "detail": " ".join(problems)}]
        else:
            reply, source = draft.strip(), "llm"

    return _response(text, today, status, action, reply, parsed=parsed, scheduler_result=result,
                     verification=checks, escalation_reason=escalation, reply_source=source,
                     date=result["date"] if status in {"suggested", "already_scheduled"} else None)


def load_hooks(mode: str) -> tuple[Parser, ReplyWriter | None]:
    """'stub' = rule parser + template replies. 'llm' = Ashley's src/llm_client.py."""
    if mode == "stub":
        return rule_parser, None
    import llm_client  # noqa: WPS433 (imported only when asked for, so stub mode needs no API key)
    return llm_client.parse_request, getattr(llm_client, "write_reply", None)


def main():
    ap = argparse.ArgumentParser(description="Run staff requests through the scheduling pipeline.")
    ap.add_argument("request", nargs="*", help="request text (omit for interactive mode)")
    ap.add_argument("--mode", choices=["stub", "llm"], default="stub")
    ap.add_argument("--today", default=SIMULATED_TODAY.isoformat(), help="YYYY-MM-DD")
    ap.add_argument("--json", action="store_true", help="print the full PipelineResponse")
    a = ap.parse_args()

    data = sch.load_data(DATA_DIR)
    parser, writer = load_hooks(a.mode)
    today = date.fromisoformat(a.today)

    def show(text):
        r = run_request(text, data, today, parser, writer)
        if a.json:
            print(json.dumps(r, indent=2, default=str))
        else:
            print(f"[{r['status']} | staff action: {r['staff_action']}]\n{r['reply']}\n")

    if a.request:
        show(" ".join(a.request))
        return
    while (text := input("Request (or 'quit'): ").strip()).lower() not in {"quit", "q", "exit"}:
        if text:
            show(text)


if __name__ == "__main__":
    main()
