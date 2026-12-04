"""Unit tests for src/scheduler.py. Run from the repo root:  pytest -q

Part 1 uses tiny hand-made fixtures (exact, easy to reason about).
Part 2 runs sanity checks on the real data files in data/.
"""
import sys
from datetime import date
from pathlib import Path

import pandas as pd
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
import scheduler as s  # noqa: E402
from config import SIMULATED_TODAY  # noqa: E402

APPT_COLS = ["appointment_id", "patient_id", "provider_id", "facility", "date",
             "visit_type", "status", "source"]


def make_data(patients, schedule, appts=(), holidays=()):
    return s.ClinicData(
        patients=pd.DataFrame(patients).fillna("").astype(str),
        provider_schedule=pd.DataFrame(schedule, columns=["provider_id", "facility", "week_of_month", "weekday"]),
        appointments=pd.DataFrame(list(appts), columns=APPT_COLS).astype(str),
        holidays=pd.DataFrame(list(holidays), columns=["date", "provider_id", "description"]).astype(str))


def patient(pid, first, last, week=3, weekday="Friday", cadence="monthly", last_routine="", provider="NP1", facility="F1"):
    return dict(patient_id=pid, first_name=first, last_name=last, facility=facility, provider_id=provider,
                week_of_month=week, weekday=weekday, cadence=cadence, last_routine_date=last_routine)


def appt(i, pid, d, visit_type="acute", provider="NP1", status="scheduled"):
    return (f"A{i}", pid, provider, "F1", d, visit_type, status, "test")


SCHEDULE = [("NP1", "F1", 3, "Friday"), ("NP1", "F1", 1, "Tuesday")]


# ---------------- calendar helpers ----------------
@pytest.mark.parametrize("y,m,w,wd,expected", [
    (2026, 12, 3, "Friday", date(2026, 12, 18)),
    (2026, 12, 4, "Friday", date(2026, 12, 25)),
    (2026, 6, 1, "Monday", date(2026, 6, 1)),      # month starts on the weekday itself
    (2026, 2, 4, "Saturday", date(2026, 2, 28)),
    (2024, 2, 4, "Thursday", date(2024, 2, 22)),   # leap year
])
def test_nth_weekday(y, m, w, wd, expected):
    assert s.nth_weekday(y, m, w, wd) == expected


def test_nth_weekday_rejects_fifth_week():
    with pytest.raises(ValueError):
        s.nth_weekday(2026, 6, 5, "Monday")


def test_add_months_wraps_year():
    assert s.add_months(2026, 11, 3) == (2027, 2)
    assert s.add_months(2026, 1, -1) == (2025, 12)


# ---------------- provider visit days ----------------
def test_visit_days_skip_holidays():
    data = make_data([patient("P1", "A", "B")], SCHEDULE, holidays=[("2026-12-18", "ALL", "Test holiday")])
    days = s.provider_visit_days("NP1", "F1", date(2026, 12, 1), date(2026, 12, 31), data)
    assert date(2026, 12, 18) not in days and date(2026, 12, 1) in days


def test_visit_days_skip_provider_time_off_only_for_that_provider():
    data = make_data([patient("P1", "A", "B")], SCHEDULE + [("NP2", "F1", 3, "Friday")],
                     holidays=[("2026-12-18", "NP2", "Vacation")])
    assert date(2026, 12, 18) in s.provider_visit_days("NP1", "F1", date(2026, 12, 1), date(2026, 12, 31), data)
    assert date(2026, 12, 18) not in s.provider_visit_days("NP2", "F1", date(2026, 12, 1), date(2026, 12, 31), data)


# ---------------- routine dates ----------------
def test_routine_monthly_uses_month_after_last_visit():
    p = patient("P1", "A", "B", last_routine="2026-05-21")
    data = make_data([p], SCHEDULE)
    r = s.find_slot("P1", "routine", date(2026, 6, 1), data)
    assert r["status"] == "ok" and r["date"] == "2026-06-19"   # 3rd Friday of June


def test_routine_overdue_uses_soonest_pattern_date_and_warns():
    p = patient("P1", "A", "B", last_routine="2026-01-10")
    data = make_data([p], SCHEDULE)
    r = s.find_slot("P1", "routine", date(2026, 6, 1), data)
    assert r["date"] == "2026-06-19" and any("Overdue" in w for w in r["warnings"])


def test_routine_q3m_waits_three_months():
    p = patient("P1", "A", "B", cadence="q3m", last_routine="2026-05-15")
    data = make_data([p], SCHEDULE)
    r = s.find_slot("P1", "routine", date(2026, 6, 1), data)
    assert r["date"] == "2026-08-21"                            # 3rd Friday of August


def test_routine_twice_monthly_uses_second_pattern_date():
    p = patient("P1", "A", "B", week=1, weekday="Tuesday", cadence="twice_monthly")
    data = make_data([p], [("NP1", "F1", 1, "Tuesday"), ("NP1", "F1", 3, "Tuesday")])
    r = s.find_slot("P1", "routine", date(2026, 6, 3), data)    # after 1st Tue (Jun 2)
    assert r["date"] == "2026-06-16"                            # 3rd Tuesday


def test_routine_missing_last_date_is_flagged():
    data = make_data([patient("P1", "A", "B")], SCHEDULE)
    r = s.find_slot("P1", "routine", date(2026, 6, 1), data)
    assert r["status"] == "ok" and any("No last routine" in w for w in r["warnings"])


def test_routine_on_holiday_moves_to_next_provider_day_with_warning():
    p = patient("P1", "A", "B", last_routine="2026-05-21")
    data = make_data([p], SCHEDULE, holidays=[("2026-06-19", "ALL", "Juneteenth")])
    r = s.find_slot("P1", "routine", date(2026, 6, 1), data)
    assert r["date"] != "2026-06-19" and r["status"] == "ok"
    assert any("Juneteenth" in w for w in r["warnings"])


def test_routine_already_scheduled_is_reported_not_duplicated():
    p = patient("P1", "A", "B", last_routine="2026-05-21")
    data = make_data([p], SCHEDULE, appts=[appt(1, "P1", "2026-06-19", "routine")])
    r = s.find_slot("P1", "routine", date(2026, 6, 1), data)
    assert r["status"] == "ok" and r["already_scheduled"] and r["date"] == "2026-06-19"


def test_hospice_goes_to_human_review():
    data = make_data([patient("P1", "A", "B", cadence="hospice")], SCHEDULE)
    assert s.find_slot("P1", "routine", date(2026, 6, 1), data)["status"] == "needs_human_review"


# ---------------- acute / hospital follow-up ----------------
def test_acute_picks_nearest_provider_day_after_today():
    data = make_data([patient("P1", "A", "B")], SCHEDULE)
    r = s.find_slot("P1", "acute", date(2026, 6, 1), data)      # Mon Jun 1 -> next is Tue Jun 2
    assert r["status"] == "ok" and r["date"] == "2026-06-02"


def test_acute_never_returns_today_or_past():
    data = make_data([patient("P1", "A", "B")], SCHEDULE)
    r = s.find_slot("P1", "acute", date(2026, 6, 2), data)      # today is itself a visit day
    assert r["date"] > "2026-06-02"


def test_hospital_followup_warns_when_later_than_7_days():
    data = make_data([patient("P1", "A", "B")], [("NP1", "F1", 3, "Friday")])
    r = s.find_slot("P1", "hospital_followup", date(2026, 6, 1), data)   # next visit Jun 19
    assert r["status"] == "ok" and any("7 days" in w for w in r["warnings"])


def test_unclear_visit_type_needs_human_review():
    data = make_data([patient("P1", "A", "B")], SCHEDULE)
    assert s.find_slot("P1", "unclear", date(2026, 6, 1), data)["status"] == "needs_human_review"


def test_unknown_patient_id_not_found():
    data = make_data([patient("P1", "A", "B")], SCHEDULE)
    assert s.find_slot("P999", "acute", date(2026, 6, 1), data)["status"] == "not_found"


# ---------------- constraints ----------------
def test_patient_weekly_limit_blocks():
    data = make_data([patient("P1", "A", "B")], SCHEDULE, appts=[appt(1, "P1", "2026-06-04")])  # Thu, same week as Tue Jun 2
    r = s.find_slot("P1", "acute", date(2026, 6, 1), data)
    assert r["status"] == "blocked" and r["existing_visit"] == "2026-06-04" and r["date"] is None


def test_cancelled_visit_does_not_count():
    data = make_data([patient("P1", "A", "B")], SCHEDULE, appts=[appt(1, "P1", "2026-06-04", status="cancelled")])
    assert s.find_slot("P1", "acute", date(2026, 6, 1), data)["status"] == "ok"


def test_week_boundary_sunday_to_monday_is_new_week():
    # visit on Sun Jun 7 is in the week of Jun 1; Tue Jun 9 is the next week -> allowed
    data = make_data([patient("P1", "A", "B")], [("NP1", "F1", 2, "Tuesday")], appts=[appt(1, "P1", "2026-06-07")])
    assert s.find_slot("P1", "acute", date(2026, 6, 1), data)["status"] == "ok"


def test_provider_daily_limit_skips_to_next_day():
    people = [patient(f"P{i}", "A", f"N{i}") for i in range(1, 17)]
    full = [appt(i, f"P{i}", "2026-06-02") for i in range(2, 17)]   # 15 visits on Jun 2
    data = make_data(people, SCHEDULE, appts=full)
    r = s.find_slot("P1", "acute", date(2026, 6, 1), data)
    assert r["status"] == "ok" and r["date"] == "2026-06-19"
    assert r["skipped_days"][0]["date"] == "2026-06-02"


def test_provider_with_14_visits_still_has_room():
    people = [patient(f"P{i}", "A", f"N{i}") for i in range(1, 16)]
    data = make_data(people, SCHEDULE, appts=[appt(i, f"P{i}", "2026-06-02") for i in range(2, 15)] )  # 13 others
    r = s.find_slot("P1", "acute", date(2026, 6, 1), data)
    assert r["date"] == "2026-06-02" and r["provider_load_after"] == 14


def test_other_providers_visits_do_not_count_toward_limit():
    people = [patient(f"P{i}", "A", f"N{i}") for i in range(1, 18)]
    other = [appt(i, f"P{i}", "2026-06-02", provider="NP9") for i in range(2, 17)]
    data = make_data(people, SCHEDULE, appts=other)
    assert s.find_slot("P1", "acute", date(2026, 6, 1), data)["date"] == "2026-06-02"


# ---------------- patient lookup ----------------
PEOPLE = [patient("P1", "Maria", "Garcia"), patient("P2", "Maria", "Lopez"), patient("P3", "Maria", "Lopez", facility="F2"),
          patient("P4", "Ana", "Lopez"), patient("P5", "James", "Brown"), patient("P6", "Linda", "Brown")]


@pytest.mark.parametrize("query,status,n", [
    ("Maria Garcia", "ok", 1), ("Mrs. Garcia", "ok", 1), ("garcia, maria", "ok", 1), ("MARIA   GARCIA", "ok", 1),
    ("Ana Lopez", "ok", 1), ("Maria Lopez", "ambiguous", 2), ("Lopez", "ambiguous", 3), ("Mr. Brown", "ambiguous", 2),
    ("Carlos Garcia", "ambiguous", 1),     # same last name, different first name -> confirm
    ("Garsia", "ambiguous", 1),            # typo -> suggest, never auto-pick
    ("John Smith", "not_found", 0), ("", "not_found", 0)])
def test_find_patient(query, status, n):
    r = s.find_patient(query, make_data(PEOPLE, SCHEDULE))
    assert r["status"] == status and len(r["matches"]) == n


def test_typo_match_is_flagged_fuzzy():
    assert s.find_patient("Garsia", make_data(PEOPLE, SCHEDULE))["fuzzy"] is True


# ---------------- real data files ----------------
@pytest.fixture(scope="module")
def real():
    return s.load_data(ROOT / "data")


def test_real_patients_unique_and_valid(real):
    p = real.patients
    assert p["patient_id"].is_unique and len(p) == 100
    assert set(p["cadence"]) <= set(s.CADENCE_MONTHS) | {"hospice"}
    assert p["week_of_month"].astype(int).between(1, 4).all()
    assert set(p["weekday"].str.lower()) <= set(s.WEEKDAYS)


def test_real_every_patient_pattern_exists_in_provider_schedule(real):
    sched = {tuple(r) for r in real.provider_schedule[["provider_id", "facility", "week_of_month", "weekday"]].itertuples(index=False)}
    for r in real.patients.itertuples():
        assert (r.provider_id, r.facility, int(r.week_of_month), r.weekday) in sched


def test_real_seed_appointments_respect_rules(real):
    a = real.appointments[real.appointments["status"] == "scheduled"]
    assert a.groupby(["provider_id", "date"]).size().max() <= s.MAX_VISITS_PER_PROVIDER_DAY
    weeks = a["date"].map(lambda x: (s.week_start(s.to_date(x))))
    assert a.assign(week=weeks).groupby(["patient_id", "week"]).size().max() <= s.MAX_VISITS_PER_PATIENT_WEEK


def test_real_no_visit_on_holiday(real):
    for r in real.appointments.itertuples():
        assert s.blocked_reason(s.to_date(r.date), r.provider_id, real) is None


def test_real_every_patient_gets_a_defined_routine_outcome(real):
    today = SIMULATED_TODAY
    for pid in real.patients["patient_id"]:
        r = s.find_slot(pid, "routine", today, real)
        assert r["status"] in {"ok", "needs_human_review"}
        if r["status"] == "ok":
            assert date.fromisoformat(r["date"]) > today


def test_real_no_synthetic_data_leftovers(real):
    assert not real.patients["facility"].str.match(r"Facility\d+_NP\d").any()
    assert not real.patients["last_name"].str.match(r"Last\d+").any()
    assert real.facilities["facility"].is_unique and set(real.patients["facility"]) <= set(real.facilities["facility"])
    assert set(real.patients["provider_id"]) <= set(real.providers["provider_id"])


def test_real_last_routine_dates_match_patient_pattern(real):
    for r in real.patients.itertuples():
        if r.last_routine_date and r.cadence != "twice_monthly":
            d = date.fromisoformat(r.last_routine_date)
            assert d < SIMULATED_TODAY
            assert d == s.nth_weekday(d.year, d.month, int(r.week_of_month), r.weekday)


def test_real_one_provider_day_is_full(real):
    full = real.appointments[real.appointments["source"] == "seeded_test_scenario"]
    assert len(full) > 0 and full["date"].nunique() == 1
    assert s.provider_day_count("NP1", date.fromisoformat(full["date"].iloc[0]), real) == s.MAX_VISITS_PER_PROVIDER_DAY


# ---------------- scenario file (ground truth for the whole scheduling step) ----------------
SCENARIOS = pd.read_csv(ROOT / "tests" / "scenarios.csv", dtype=str).fillna("")


@pytest.mark.parametrize("row", SCENARIOS.to_dict("records"), ids=SCENARIOS["scenario_id"])
def test_scenarios_file(real, row):
    today = date.fromisoformat(row["today"]) if row["today"] else SIMULATED_TODAY
    r = s.schedule_request(row["patient_name"], row["visit_type"], today, real)
    assert r["status"] == row["expected_status"], r["reason"]
    if row["expected_date"]:
        assert r["date"] == row["expected_date"]
    if row["expected_status"] in {"blocked", "needs_human_review", "not_found"}:
        assert r["date"] is None            # never offer a date when we refuse
    assert len(r["candidates"]) == int(row["expected_candidates"])


# ---------------- provider-day consistency (twice-monthly gap) ----------------
def test_is_provider_pattern_day():
    data = make_data([patient("P1", "A", "B")], [("NP1", "F1", 3, "Friday")])
    assert s.is_provider_pattern_day("NP1", "F1", date(2026, 12, 18), data)        # 3rd Friday
    assert not s.is_provider_pattern_day("NP1", "F1", date(2026, 12, 11), data)    # 2nd Friday
    assert not s.is_provider_pattern_day("NP1", "F1", date(2026, 12, 25), data)    # 4th Friday
    assert not s.is_provider_pattern_day("NP1", "F2", date(2026, 12, 18), data)    # other facility
    assert not s.is_provider_pattern_day("NP2", "F1", date(2026, 12, 18), data)    # other provider
    assert not s.is_provider_pattern_day("NP1", "F1", date(2026, 12, 29), data)    # 5th Tuesday never matches


def test_routine_date_not_on_provider_day_goes_to_human_review():
    # twice-monthly patient whose second pattern (3rd Tuesday) is missing from the provider schedule
    p = patient("P1", "A", "B", week=1, weekday="Tuesday", cadence="twice_monthly")
    data = make_data([p], [("NP1", "F1", 1, "Tuesday")])
    r = s.find_slot("P1", "routine", date(2026, 6, 3), data)   # first visit (Jun 2) has passed
    assert r["status"] == "needs_human_review" and r["date"] is None
    assert "not a day" in r["reason"]


def test_real_twice_monthly_second_visit_is_in_provider_schedule(real):
    sched = {tuple(r) for r in real.provider_schedule[["provider_id", "facility", "week_of_month", "weekday"]].itertuples(index=False)}
    twice = real.patients[real.patients["cadence"] == "twice_monthly"]
    assert len(twice) > 0
    for r in twice.itertuples():
        w = int(r.week_of_month)
        second = w + 2 if w <= 2 else w - 2
        assert (r.provider_id, r.facility, w, r.weekday) in sched
        assert (r.provider_id, r.facility, second, r.weekday) in sched, r.patient_id


def test_real_all_appointments_are_on_provider_days(real):
    for r in real.appointments.itertuples():
        assert s.is_provider_pattern_day(r.provider_id, r.facility, s.to_date(r.date), real), r.appointment_id


def test_real_suggested_routine_dates_are_always_provider_days(real):
    from datetime import timedelta
    for pid in real.patients["patient_id"]:
        for offset in range(0, 120, 7):          # many different "today" values
            r = s.find_slot(pid, "routine", SIMULATED_TODAY + timedelta(days=offset), real)
            if r["status"] == "ok":
                d = date.fromisoformat(r["date"])
                assert s.is_provider_pattern_day(r["provider_id"], r["facility"], d, real), (pid, r["date"])
