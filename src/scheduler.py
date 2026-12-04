"""Deterministic scheduling logic (Person B).

The LLM never does calendar math. It only extracts the request; this module finds
patients, computes dates and enforces the scheduling rules. Every function is pure
(no hidden 'today'), so results are repeatable and easy to unit test.

Result statuses follow docs/contracts.md: ok | blocked | needs_human_review | not_found
"""
from __future__ import annotations

import calendar
import difflib
import re
from dataclasses import dataclass
from datetime import date, timedelta
from pathlib import Path

import pandas as pd

# ---- Business rules (change here, not in the logic) -------------------------
MAX_VISITS_PER_PROVIDER_DAY = 15
MAX_VISITS_PER_PATIENT_WEEK = 1
HOSPITAL_FOLLOWUP_TARGET_DAYS = 7
DEFAULT_LEAD_DAYS = 1          # earliest suggested visit = tomorrow
DEFAULT_HORIZON_DAYS = 120     # how far ahead we search

WEEKDAYS = {"monday": 0, "tuesday": 1, "wednesday": 2, "thursday": 3,
            "friday": 4, "saturday": 5, "sunday": 6}
CADENCE_MONTHS = {"monthly": 1, "q2m": 2, "q3m": 3, "twice_monthly": 1}
VISIT_TYPES = {"routine", "acute", "hospital_followup"}


@dataclass
class ClinicData:
    patients: pd.DataFrame
    provider_schedule: pd.DataFrame
    appointments: pd.DataFrame
    holidays: pd.DataFrame
    facilities: pd.DataFrame | None = None
    providers: pd.DataFrame | None = None


def load_data(data_dir: str | Path = "data") -> ClinicData:
    d = Path(data_dir)
    patients = pd.read_csv(d / "patients.csv", dtype=str).fillna("")
    sched = pd.read_csv(d / "provider_schedule.csv", dtype={"week_of_month": int})
    appts = pd.read_csv(d / "appointments.csv", dtype=str).fillna("")
    hol = pd.read_csv(d / "holidays.csv", dtype=str).fillna("")
    fac = pd.read_csv(d / "facilities.csv", dtype=str).fillna("") if (d / "facilities.csv").exists() else None
    prov = pd.read_csv(d / "providers.csv", dtype=str).fillna("") if (d / "providers.csv").exists() else None
    return ClinicData(patients, sched, appts, hol, fac, prov)


def to_date(value) -> date | None:
    if value is None or value == "" or (isinstance(value, float) and pd.isna(value)):
        return None
    if isinstance(value, date):
        return value
    return date.fromisoformat(str(value)[:10])


# ---- Calendar helpers ---------------------------------------------------------
def nth_weekday(year: int, month: int, week: int, weekday: str | int) -> date:
    """Date of the Nth (1-4) given weekday of a month, e.g. 3rd Friday of Dec 2026."""
    if not 1 <= week <= 4:
        raise ValueError("week must be 1-4")
    wd = WEEKDAYS[weekday.lower()] if isinstance(weekday, str) else weekday
    first = date(year, month, 1)
    return first + timedelta(days=(wd - first.weekday()) % 7 + 7 * (week - 1))


def add_months(year: int, month: int, n: int) -> tuple[int, int]:
    idx = year * 12 + (month - 1) + n
    return idx // 12, idx % 12 + 1


def week_start(d: date) -> date:
    """Monday of the ISO week containing d (weeks run Monday-Sunday)."""
    return d - timedelta(days=d.weekday())


def blocked_reason(d: date, provider: str, data: ClinicData) -> str | None:
    h = data.holidays
    hit = h[(h["date"] == d.isoformat()) & (h["provider_id"].isin(["ALL", provider]))]
    return None if hit.empty else str(hit.iloc[0]["description"])


# ---- Provider visit days --------------------------------------------------------
def provider_visit_days(provider: str, facility: str, start: date, end: date,
                        data: ClinicData, include_blocked: bool = False) -> list[date]:
    """Dates in [start, end] when `provider` visits `facility` (holidays/time off removed)."""
    rows = data.provider_schedule[(data.provider_schedule["provider_id"] == provider)
                                  & (data.provider_schedule["facility"] == facility)]
    days: set[date] = set()
    y, m = start.year, start.month
    while (y, m) <= (end.year, end.month):
        for _, r in rows.iterrows():
            d = nth_weekday(y, m, int(r["week_of_month"]), r["weekday"])
            if start <= d <= end and (include_blocked or not blocked_reason(d, provider, data)):
                days.add(d)
        y, m = add_months(y, m, 1)
    return sorted(days)


def is_provider_pattern_day(provider: str, facility: str, d: date, data: ClinicData) -> bool:
    """True if `d` falls on a week/weekday pattern on which the provider visits the facility."""
    week = (d.day - 1) // 7 + 1
    sched = data.provider_schedule
    hit = sched[(sched["provider_id"] == provider) & (sched["facility"] == facility)
                & (sched["week_of_month"] == week) & (sched["weekday"].str.lower() == calendar.day_name[d.weekday()].lower())]
    return not hit.empty


# ---- Constraints ----------------------------------------------------------------
def _scheduled(data: ClinicData) -> pd.DataFrame:
    a = data.appointments
    return a[a["status"] == "scheduled"]


def provider_day_count(provider: str, d: date, data: ClinicData) -> int:
    a = _scheduled(data)
    return int(((a["provider_id"] == provider) & (a["date"] == d.isoformat())).sum())


def patient_week_visits(patient_id: str, d: date, data: ClinicData) -> list[date]:
    """Existing scheduled visits of the patient in the same Monday-Sunday week as d."""
    a = _scheduled(data)
    mine = [to_date(x) for x in a.loc[a["patient_id"] == patient_id, "date"]]
    ws = week_start(d)
    return [x for x in mine if ws <= x < ws + timedelta(days=7)]


# ---- Patient lookup ---------------------------------------------------------------
_TITLES = {"mr", "mrs", "ms", "miss", "dr", "sr", "sra"}


def _tokens(text: str) -> list[str]:
    text = re.sub(r"[^\w\s,]", "", text.lower())
    return [t for t in re.split(r"[\s,]+", text) if t and t not in _TITLES]


def _summary(row) -> dict:
    return {k: row[k] for k in ("patient_id", "first_name", "last_name", "facility", "provider_id")}


def find_patient(name: str, data: ClinicData) -> dict:
    """Return {'status': 'ok'|'ambiguous'|'not_found', 'matches': [...], 'fuzzy': bool}.

    Never guesses: several matches, a different first name, or a possible typo are all
    'ambiguous' so a human confirms.
    """
    p = data.patients
    last_col, first_col = p["last_name"].str.lower(), p["first_name"].str.lower()
    toks = _tokens(name)
    if "," in name and len(toks) >= 2:          # "Garcia, Maria"
        toks = toks[1:] + toks[:1]
    if not toks:
        return {"status": "not_found", "matches": [], "fuzzy": False}
    last = toks[-1]
    first = toks[0] if len(toks) > 1 else None

    def result(rows, fuzzy=False, force_ambiguous=False):
        matches = [_summary(r) for _, r in rows.iterrows()]
        if not matches:
            return {"status": "not_found", "matches": [], "fuzzy": False}
        ok = len(matches) == 1 and not fuzzy and not force_ambiguous
        return {"status": "ok" if ok else "ambiguous", "matches": matches, "fuzzy": fuzzy}

    if first:
        exact = p[(last_col == last) & (first_col == first)]
        if not exact.empty:
            return result(exact)
    same_last = p[last_col == last]
    if not same_last.empty:
        return result(same_last, force_ambiguous=first is not None)
    close = difflib.get_close_matches(last, sorted(set(last_col)), n=3, cutoff=0.8)
    if close:
        return result(p[last_col.isin(close)], fuzzy=True)
    return {"status": "not_found", "matches": [], "fuzzy": False}


# ---- Routine date -------------------------------------------------------------------
def next_routine_date(patient: pd.Series, today: date, data: ClinicData) -> dict:
    """Next routine visit from the patient's pattern (Week + Day) and cadence."""
    cadence = patient["cadence"] or "monthly"
    if cadence == "hospice":
        return {"date": None, "note": "Hospice patient: routine cadence needs staff review."}
    w, wd = int(patient["week_of_month"]), patient["weekday"]
    weeks = [w, w + 2 if w <= 2 else w - 2] if cadence == "twice_monthly" else [w]
    last = to_date(patient["last_routine_date"])
    step = CADENCE_MONTHS[cadence]
    note, overdue = "", False

    def month_dates(y, m):
        return sorted(nth_weekday(y, m, k, wd) for k in weeks)

    def first_after_today(y, m):
        for _ in range(60):
            for d in month_dates(y, m):
                if d > today:
                    return d
            y, m = add_months(y, m, 1)

    if cadence != "twice_monthly" and last:
        y, m = add_months(last.year, last.month, step)
        due = month_dates(y, m)[0]
        if due > today:
            result = due
        else:
            overdue = True
            note = f"Overdue since {due.isoformat()}; soonest pattern date used."
            result = first_after_today(today.year, today.month)
    else:
        result = first_after_today(today.year, today.month)
        if not last and cadence != "twice_monthly":
            note = "No last routine date on file; next pattern date used."

    reason = blocked_reason(result, patient["provider_id"], data)
    if reason:
        later = provider_visit_days(patient["provider_id"], patient["facility"],
                                    result, result + timedelta(days=60), data)
        note = (note + " " if note else "") + (
            f"Pattern date {result.isoformat()} falls on '{reason}'; moved to next provider visit day.")
        result = later[0] if later else None
    return {"date": result, "note": note.strip(), "overdue": overdue}


def provider_name(provider_id: str, data: ClinicData) -> str:
    if data.providers is None:
        return provider_id
    hit = data.providers[data.providers["provider_id"] == provider_id]
    return provider_id if hit.empty else str(hit.iloc[0]["provider_name"])


# ---- Main entry point -----------------------------------------------------------------
def _result(status, patient=None, visit_type=None, d=None, reason="", data=None, **extra) -> dict:
    out = {"status": status,
           "patient_id": None if patient is None else patient["patient_id"],
           "patient_name": None if patient is None else f"{patient['first_name']} {patient['last_name']}",
           "visit_type": visit_type,
           "provider_id": None if patient is None else patient["provider_id"],
           "provider_name": None if patient is None or data is None else provider_name(patient["provider_id"], data),
           "facility": None if patient is None else patient["facility"],
           "date": d.isoformat() if d else None,
           "reason": reason, "warnings": [], "skipped_days": [], "existing_visit": None,
           "already_scheduled": False, "candidates": []}
    out.update(extra)
    return out


def find_slot(patient_id: str, visit_type: str, today: date, data: ClinicData,
              lead_days: int = DEFAULT_LEAD_DAYS, horizon_days: int = DEFAULT_HORIZON_DAYS) -> dict:
    """Suggest a visit date (never books). Pure function of its inputs."""
    rows = data.patients[data.patients["patient_id"] == patient_id]
    if rows.empty:
        return _result("not_found", reason=f"No patient with id {patient_id}.")
    patient = rows.iloc[0]
    if visit_type not in VISIT_TYPES:
        return _result("needs_human_review", patient, visit_type, data=data,
                       reason="Visit type is unclear; staff must choose routine, acute or hospital follow-up.")

    provider, facility = patient["provider_id"], patient["facility"]
    earliest = today + timedelta(days=lead_days)
    warnings: list[str] = []

    if visit_type == "routine":
        # If a routine visit is already on the calendar, report it instead of creating a duplicate.
        a = _scheduled(data)
        mine = a[(a["patient_id"] == patient_id) & (a["visit_type"] == "routine")]
        upcoming = sorted(x for x in (to_date(v) for v in mine["date"]) if x >= earliest)
        if upcoming and is_provider_pattern_day(provider, facility, upcoming[0], data):
            d = upcoming[0]
            return _result("ok", patient, visit_type, d, data=data, reason=
                           f"Routine visit already scheduled for {d.isoformat()} "
                           f"({calendar.day_name[d.weekday()]}); no new booking needed.",
                           existing_visit=d.isoformat(), already_scheduled=True)
        info = next_routine_date(patient, today, data)
        if info["date"] is None:
            return _result("needs_human_review", patient, visit_type, data=data, reason=info["note"])
        if info["note"]:
            warnings.append(info["note"])
        start = info["date"]
        if not is_provider_pattern_day(provider, facility, start, data):
            return _result("needs_human_review", patient, visit_type, data=data,
                           reason=(f"The routine date {start.isoformat()} is not a day {provider} visits {facility}. "
                                   "Staff must choose a date."))
        later = provider_visit_days(provider, facility, start,
                                    start + timedelta(days=horizon_days), data)
        # the routine date itself comes first; later visit days are fallbacks only if it is full
        candidates = [start] + [d for d in later if d > start]
    else:
        candidates = provider_visit_days(provider, facility, earliest,
                                         today + timedelta(days=horizon_days), data)

    skipped = []
    for d in candidates:
        clash = patient_week_visits(patient_id, d, data)
        if len(clash) >= MAX_VISITS_PER_PATIENT_WEEK:
            return _result("blocked", patient, visit_type, data=data,
                           reason=(f"Patient already has a visit on {clash[0].isoformat()} in the week of "
                                   f"{week_start(d).isoformat()} (limit {MAX_VISITS_PER_PATIENT_WEEK} per week)."),
                           warnings=warnings, skipped_days=skipped,
                           existing_visit=clash[0].isoformat())
        load = provider_day_count(provider, d, data)
        if load >= MAX_VISITS_PER_PROVIDER_DAY:
            skipped.append({"date": d.isoformat(),
                            "reason": f"{provider} already has {load} visits (limit {MAX_VISITS_PER_PROVIDER_DAY})."})
            continue
        if visit_type == "hospital_followup" and (d - today).days > HOSPITAL_FOLLOWUP_TARGET_DAYS:
            warnings.append(f"Date is {(d - today).days} days out; hospital follow-up target is "
                            f"{HOSPITAL_FOLLOWUP_TARGET_DAYS} days. Consider staff review.")
        reason = f"{provider} visits {facility} on {d.isoformat()} ({calendar.day_name[d.weekday()]})."
        return _result("ok", patient, visit_type, d, reason, data=data, warnings=warnings,
                       skipped_days=skipped, provider_load_after=load + 1)

    return _result("needs_human_review", patient, visit_type, data=data,
                   reason=f"No available visit day found within {horizon_days} days.",
                   warnings=warnings, skipped_days=skipped)


def schedule_request(patient_name: str | None, visit_type: str, today: date, data: ClinicData, **kwargs) -> dict:
    """What the pipeline calls: parsed request (name + visit type) -> verified result.

    Resolves the patient first and only schedules when exactly one patient matches.
    """
    if not patient_name or not patient_name.strip():
        return _result("needs_human_review", reason="No patient name was given; staff must identify the patient.")
    found = find_patient(patient_name, data)
    if found["status"] == "not_found":
        return _result("not_found", visit_type=visit_type,
                       reason=f"No patient found matching '{patient_name}'. Please check the name.")
    if found["status"] == "ambiguous":
        why = "possible spelling variation" if found["fuzzy"] else "more than one possible match"
        return _result("needs_human_review", visit_type=visit_type, candidates=found["matches"],
                       reason=f"Could not identify the patient from '{patient_name}' ({why}). "
                              "Staff must choose the correct patient.")
    return find_slot(found["matches"][0]["patient_id"], visit_type, today, data, **kwargs)
