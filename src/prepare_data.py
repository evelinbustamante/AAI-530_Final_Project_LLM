"""Build the synthetic clinic dataset from the structure of the Google Sheets census.

Usage:  python src/prepare_data.py CENSUS.xlsx
Writes: data/patients.csv, providers.csv, facilities.csv, provider_schedule.csv,
        appointments.csv, holidays.csv

What is taken from the census: only the *structure* (which provider covers which facility, each
patient's week/weekday pattern and visit cadence). Everything identifying is replaced:
  - patient names, facility names/addresses and provider names are fictional
  - all dates (last routine visits, upcoming appointments) are regenerated from the visit
    pattern around SIMULATED_TODAY (src/config.py); no real date is copied
The script uses fixed random seeds, so re-running it gives identical files.
"""
from __future__ import annotations

import argparse
import random
import re
import sys
from datetime import date, timedelta
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).parent))
import scheduler as sch  # noqa: E402
from config import SIMULATED_TODAY as REFERENCE_TODAY  # noqa: E402

CADENCE_MAP = {"": "monthly", "twice a month": "twice_monthly", "q2m": "q2m",
               "q3m": "q3m", "hospice": "hospice"}

# Fictional providers and facilities (census labels Facility1_NP1 ... Facility10_NP5 map in order).
PROVIDERS = [("NP1", "Emily Carter, NP"), ("NP2", "David Nguyen, NP"), ("NP3", "Rachel Thompson, NP"),
             ("NP4", "Marcus Reed, NP"), ("NP5", "Priya Patel, NP")]
FACILITIES = [  # (name, street address) - all fictional
    ("Sunrise Meadows Care Center", "1200 Meadow Lane, Houston, TX 77001"),
    ("Oakwood Senior Living", "455 Oakwood Drive, Houston, TX 77002"),
    ("Willow Creek Nursing & Rehab", "78 Willow Creek Road, Houston, TX 77003"),
    ("Magnolia Gardens Assisted Living", "2310 Magnolia Court, Houston, TX 77004"),
    ("Heritage Park Care Center", "910 Heritage Park Blvd, Houston, TX 77005"),
    ("Riverbend Senior Residence", "5 Riverbend Way, Houston, TX 77006"),
    ("Cedar Grove Health & Rehab", "3300 Cedar Grove Street, Houston, TX 77007"),
    ("Bayou Pines Assisted Living", "614 Bayou Pines Avenue, Houston, TX 77008"),
    ("Lakeside Manor", "88 Lakeside Circle, Houston, TX 77009"),
    ("Pinecrest Village", "1750 Pinecrest Parkway, Houston, TX 77010"),
]

FIRST = ["James", "Mary", "John", "Patricia", "Robert", "Linda", "Michael", "Barbara", "William",
         "Susan", "David", "Karen", "Richard", "Nancy", "Joseph", "Betty", "Thomas", "Helen",
         "Charles", "Sandra", "Daniel", "Donna", "Paul", "Carol", "George", "Ruth", "Frank",
         "Sharon", "Henry", "Dorothy", "Walter", "Ruby", "Arthur", "Alice", "Ralph", "Gloria"]
LAST = ["Smith", "Johnson", "Williams", "Jones", "Miller", "Davis", "Wilson", "Anderson", "Taylor",
        "Thomas", "Moore", "Martin", "Jackson", "Thompson", "White", "Harris", "Clark", "Lewis",
        "Robinson", "Walker", "Young", "Allen", "King", "Wright", "Scott", "Green", "Baker",
        "Adams", "Nelson", "Hill", "Campbell", "Mitchell", "Roberts", "Carter", "Phillips",
        "Evans", "Turner", "Torres", "Parker", "Collins", "Edwards", "Stewart", "Morris"]
# Fixed patients (row index in the census) so documentation and tests can refer to them.
FORCED = {3: ("Maria", "Garcia"), 25: ("Robert", "Hall"), 40: ("Wei", "Chen"), 60: ("Ana", "Lopez"),
          12: ("Maria", "Lopez"), 47: ("Maria", "Lopez"), 70: ("James", "Brown"), 71: ("Linda", "Brown")}
# How each fixed patient's last routine date is generated (None = random like everyone else).
FORCED_MODE = {3: "on_time", 25: "overdue", 40: "missing", 60: "on_time"}

HOLIDAYS = [
    ("2026-11-26", "ALL", "Thanksgiving"), ("2026-12-25", "ALL", "Christmas Day"),
    ("2027-01-01", "ALL", "New Year's Day"), ("2027-01-18", "ALL", "Martin Luther King Jr. Day"),
    ("2027-02-15", "ALL", "Presidents' Day"),
    ("2026-12-09", "NP3", "Provider time off (sample)"), ("2026-12-10", "NP3", "Provider time off (sample)"),
    ("2026-12-11", "NP3", "Provider time off (sample)"),
]


def _pattern_date(year: int, month: int, week: int, weekday: str) -> date:
    return sch.nth_weekday(year, month, week, weekday)


def synth_last_routine(row: dict, today: date, rng: random.Random, mode: str | None) -> str:
    """Synthetic 'last routine visit' date that is consistent with the patient's own pattern."""
    cadence, w, wd = row["cadence"], row["week_of_month"], row["weekday"]
    if cadence == "hospice":
        return ""
    if mode is None:
        r = rng.random()
        mode = "missing" if r < 0.08 else "overdue" if r < 0.30 else "on_time"
    if mode == "missing":
        return ""
    if cadence == "twice_monthly":
        weeks = [w, w + 2 if w <= 2 else w - 2]
        prior = []
        for off in (0, -1):
            y, m = sch.add_months(today.year, today.month, off)
            prior += [d for d in (_pattern_date(y, m, k, wd) for k in weeks) if d < today]
        return max(prior).isoformat()
    step = sch.CADENCE_MONTHS[cadence]
    if mode == "overdue":
        months_back = step + rng.randint(1, 3)            # due date already passed
    else:                                                 # due this month or next
        months_back = step - rng.choice([0, 1])
        y, m = sch.add_months(today.year, today.month, -months_back)
        if _pattern_date(y, m, w, wd) >= today:           # last visit cannot be in the future
            months_back = step
    y, m = sch.add_months(today.year, today.month, -months_back)
    return _pattern_date(y, m, w, wd).isoformat()


def build_patients(raw: pd.DataFrame) -> pd.DataFrame:
    cad_col = [c for c in raw.columns if c.startswith("Visit Cadence")][0]
    name_rng, date_rng = random.Random(42), random.Random(7)
    combos = [(f, l) for f in FIRST for l in LAST if (f, l) not in FORCED.values()]
    name_rng.shuffle(combos)
    rows = []
    for i, r in raw.reset_index(drop=True).iterrows():
        first, last = FORCED.get(i, combos[i])
        fac_no = int(re.search(r"Facility(\d+)", str(r["Facility Address"])).group(1))
        cadence = CADENCE_MAP[str(r[cad_col]).strip().lower() if pd.notna(r[cad_col]) else ""]
        row = {"patient_id": f"P{i + 1:03d}", "first_name": first, "last_name": last,
               "facility": FACILITIES[fac_no - 1][0], "provider_id": str(r["Provider"]).strip(),
               "week_of_month": int(str(r["Week"])[0]), "weekday": str(r["Day"]).strip().capitalize(),
               "cadence": cadence}
        row["last_routine_date"] = synth_last_routine(row, REFERENCE_TODAY, date_rng, FORCED_MODE.get(i))
        rows.append(row)
    return pd.DataFrame(rows)


def build_schedule(patients: pd.DataFrame) -> pd.DataFrame:
    """A provider visits a facility on every (week, weekday) pattern that any of its patients has.

    Twice-a-month patients have a second visit two weeks away from the first (1st<->3rd, 2nd<->4th),
    so that second pattern is also a real provider visit day.
    """
    cols = ["provider_id", "facility", "week_of_month", "weekday"]
    second = patients[patients["cadence"] == "twice_monthly"].copy()
    second["week_of_month"] = second["week_of_month"].map(lambda w: w + 2 if w <= 2 else w - 2)
    both = pd.concat([patients[cols], second[cols]])
    return both.drop_duplicates().sort_values(cols).reset_index(drop=True)


def build_facilities(patients: pd.DataFrame) -> pd.DataFrame:
    prov = patients.drop_duplicates("facility").set_index("facility")["provider_id"]
    return pd.DataFrame([{"facility": n, "address": a, "provider_id": prov[n]} for n, a in FACILITIES])


def build_appointments(data: sch.ClinicData) -> pd.DataFrame:
    """Seed upcoming routine visits, then fill one provider day to the limit (test scenario)."""
    appts = []
    for _, p in data.patients.iterrows():
        info = sch.next_routine_date(p, REFERENCE_TODAY, data)
        if info["date"]:
            appts.append({"patient_id": p["patient_id"], "provider_id": p["provider_id"],
                          "facility": p["facility"], "date": info["date"].isoformat(),
                          "visit_type": "routine", "status": "scheduled", "source": "census_pattern"})
    df = pd.DataFrame(appts)

    # Scenario: NP1's first upcoming visit day is full (15/15) so the 15-per-day rule can be tested.
    np1_days = sorted({d for fac in data.provider_schedule.loc[data.provider_schedule["provider_id"] == "NP1", "facility"].unique()
                       for d in sch.provider_visit_days("NP1", fac, REFERENCE_TODAY + timedelta(days=1),
                                                        REFERENCE_TODAY + timedelta(days=30), data)})
    full_day = np1_days[0]
    have = int(((df["provider_id"] == "NP1") & (df["date"] == full_day.isoformat())).sum())
    week_busy = set(df.loc[df["date"].map(lambda x: sch.week_start(sch.to_date(x)) ==
                                          sch.week_start(full_day)), "patient_id"])
    day_facilities = {f for f in data.provider_schedule.loc[data.provider_schedule["provider_id"] == "NP1", "facility"].unique()
                      if full_day in sch.provider_visit_days("NP1", f, full_day, full_day, data)}
    pool = data.patients[(data.patients["provider_id"] == "NP1")
                         & data.patients["facility"].isin(day_facilities)
                         & ~data.patients["patient_id"].isin(week_busy)
                         & (data.patients["cadence"] != "hospice")
                         & ~data.patients.apply(lambda r: (r["first_name"], r["last_name"]) in FORCED.values(), axis=1)]
    need = sch.MAX_VISITS_PER_PROVIDER_DAY - have
    if len(pool) < need:   # not enough patients at the facilities visited that day: use any NP1 patient
        pool = data.patients[(data.patients["provider_id"] == "NP1")
                             & ~data.patients["patient_id"].isin(week_busy)
                             & (data.patients["cadence"] != "hospice")
                             & ~data.patients.apply(lambda r: (r["first_name"], r["last_name"]) in FORCED.values(), axis=1)]
    filler = [{"patient_id": p["patient_id"], "provider_id": "NP1", "facility": p["facility"],
               "date": full_day.isoformat(), "visit_type": "acute", "status": "scheduled",
               "source": "seeded_test_scenario"} for _, p in pool.tail(need).iterrows()]
    df = pd.concat([df, pd.DataFrame(filler)], ignore_index=True)
    df.insert(0, "appointment_id", [f"A{i + 1:04d}" for i in range(len(df))])
    return df.sort_values(["date", "provider_id", "appointment_id"]).reset_index(drop=True)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("census", help="path to CENSUS.xlsx")
    ap.add_argument("--out", default="data")
    args = ap.parse_args()

    raw = pd.read_excel(args.census)
    raw.columns = [c.strip() for c in raw.columns]
    out = Path(args.out)
    out.mkdir(exist_ok=True)

    patients = build_patients(raw)
    patients.to_csv(out / "patients.csv", index=False)
    build_schedule(patients).to_csv(out / "provider_schedule.csv", index=False)
    build_facilities(patients).to_csv(out / "facilities.csv", index=False)
    pd.DataFrame(PROVIDERS, columns=["provider_id", "provider_name"]).to_csv(out / "providers.csv", index=False)
    pd.DataFrame(HOLIDAYS, columns=["date", "provider_id", "description"]).to_csv(out / "holidays.csv", index=False)
    # appointments need the files above on disk, so write an empty file first
    pd.DataFrame(columns=["appointment_id", "patient_id", "provider_id", "facility", "date",
                          "visit_type", "status", "source"]).to_csv(out / "appointments.csv", index=False)
    build_appointments(sch.load_data(out)).to_csv(out / "appointments.csv", index=False)
    print(f"Wrote {len(patients)} patients to {out}/ (simulated today = {REFERENCE_TODAY})")


if __name__ == "__main__":
    main()
