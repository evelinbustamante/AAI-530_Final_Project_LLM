# Data and Scheduling Logic (Person B)

## 1. How to run it

```
pip install -r requirements.txt
python -m pytest -q                                   # all tests (about 72 cases)
python src/cli.py --patient "Maria Garcia" --type acute
python src/cli.py --patient "Garsia" --type acute --json
python src/prepare_data.py CENSUS.xlsx                # optional: rebuild data/ from the census structure
```

Run commands from the repo root (the folder that contains `src/`, `tests/` and `data/`).
The pipeline (Person A) should call **`scheduler.schedule_request(patient_name, visit_type, today, data)`**
after loading the data once with `scheduler.load_data("data")`. Use `config.SIMULATED_TODAY` for `today` in demos.

## 2. Where the data comes from

All data is synthetic and fictional. `src/prepare_data.py` keeps only the *structure* of the team's census
(which provider covers which facility, each patient's week/weekday pattern and visit cadence) and replaces
everything else:

- Patient names, facility names and addresses, and provider names are invented.
- Every date is generated from the visit pattern around the simulated today. No real date is copied.
- The raw census file is not committed to the repo. The script uses fixed seeds, so it always produces the same files.
- **Simulated today = 2026-12-01** (`src/config.py`). The tests and demo use this date so results never depend on the real clock.
- The CSVs open directly in Google Sheets or Excel if the team wants to edit them.

Facilities and providers: 100 patients, 5 providers (NP1-NP5), 10 facilities; each facility belongs to one provider.

## 3. Files and columns

| File | Rows | Columns |
|---|---|---|
| `data/patients.csv` | 100 | `patient_id` (P001-P100), `first_name`, `last_name`, `facility`, `provider_id`, `week_of_month` (1-4), `weekday`, `cadence` (`monthly`, `q2m`, `q3m`, `twice_monthly`, `hospice`), `last_routine_date` (YYYY-MM-DD or blank) |
| `data/providers.csv` | 5 | `provider_id`, `provider_name` |
| `data/facilities.csv` | 10 | `facility` (name, used as the key), `address` (fictional), `provider_id` |
| `data/provider_schedule.csv` | 47 | `provider_id`, `facility`, `week_of_month`, `weekday` (includes the second visit pattern of twice-a-month patients). Example: `NP1, Sunrise Meadows Care Center, 3, Monday` = 3rd Monday of every month |
| `data/appointments.csv` | 112 | `appointment_id`, `patient_id`, `provider_id`, `facility`, `date`, `visit_type` (`routine`/`acute`/`hospital_followup`), `status` (`scheduled`/`cancelled`; only `scheduled` counts), `source` (`census_pattern` or `seeded_test_scenario`) |
| `data/holidays.csv` | 8 | `date`, `provider_id` (`ALL` or one provider), `description` |
| `tests/scenarios.csv` | 18 | Ground truth for the scheduling step: request text, patient name, visit type, expected status/date, expected number of candidates, notes |

Example patient row: `P004, Maria, Garcia, Sunrise Meadows Care Center, NP1, 3, Monday, monthly, 2026-11-16`.
Holidays: Thanksgiving, Christmas (Fri 2026-12-25), New Year's Day (Fri 2027-01-01), MLK Day, Presidents' Day,
plus a sample NP3 time-off block on 2026-12-09 to 12-11.

## 4. Rules implemented in `src/scheduler.py`

| Rule | Value | Constant |
|---|---|---|
| Max visits per provider per day | 15 | `MAX_VISITS_PER_PROVIDER_DAY` |
| Max visits per patient per week (Monday-Sunday) | 1 | `MAX_VISITS_PER_PATIENT_WEEK` |
| Earliest suggested date | tomorrow | `DEFAULT_LEAD_DAYS` |
| Hospital follow-up target | within 7 days (warning only) | `HOSPITAL_FOLLOWUP_TARGET_DAYS` |
| Search horizon | 120 days | `DEFAULT_HORIZON_DAYS` |

**How a date is chosen**
- *Routine:* if a routine visit is already scheduled, it is returned (`already_scheduled = true`). Otherwise the date is the
  patient's week/weekday in the month after the last routine visit plus the cadence (monthly 1, Q2M 2, Q3M 3 months).
  If that date has passed, the patient is overdue and the soonest pattern date is used, with a warning. Twice-a-month
  patients use two pattern weeks (1st and 3rd, or 2nd and 4th).
- *Acute / hospital follow-up:* the first date after today when the patient's provider visits the patient's facility.
- *Holidays and time off:* never offered. A routine date on one of them moves to the next provider visit day, with a warning.
- *Safety check:* a routine date is only suggested if it falls on a day the provider visits that facility. Otherwise the result is `needs_human_review` and no date is given.
- *Provider full (15):* that day is skipped, the next one is tried, and skipped days are listed in `skipped_days`.
- *Patient already has a visit that week:* status `blocked`, with the existing visit date. The code does not search for another week.
- *Hospice, unclear visit type, no day found, unknown or ambiguous patient:* `needs_human_review`. Name not in the data: `not_found`.
- *Names:* only a single exact match is accepted. Several matches, a different first name, or a possible typo ("Garsia") return
  candidates for staff to choose. Nothing is guessed. When the code refuses, `date` is always `None`.

**Result object** (shared with A and C): `status` (`ok` / `blocked` / `needs_human_review` / `not_found`), `patient_id`, `patient_name`,
`visit_type`, `provider_id`, `provider_name`, `facility`, `date`, `reason`, `warnings`, `skipped_days`, `existing_visit`,
`already_scheduled`, `candidates`.

## 5. Scenario file (simulated today = 2026-12-01)

| ID | Request | Expected |
|---|---|---|
| S01 | Maria Garcia, routine | ok, 2026-12-21 (3rd Monday, already scheduled) |
| S02 | Maria Garcia, acute | ok, 2026-12-10. NP1 is full (15/15) on 12-08, so that day is skipped |
| S03 | Maria Garcia, hospital follow-up | ok, 2026-12-10, with a "9 days out" warning |
| S04-S05 | Robert Hall, acute / routine | ok, 2026-12-11 / 2026-12-22 |
| S06 | Wei Chen, routine | ok, 2027-01-06. NP3 is off 12-09 to 12-11, so the visit moves to the next NP3 day |
| S07-S08 | Wei Chen acute; Ana Lopez acute | ok, 2026-12-02; 2026-12-04 |
| S09 | Alice Evans, routine | ok, 2027-01-08. The pattern date 12-25 is Christmas and 2027-01-01 is a holiday |
| S10 | John Smith, acute | blocked: already has a visit on 2026-12-08 that week |
| S11-S13 | Maria Lopez; "Brown"; "Garsia" | needs_human_review with 2, 2 and 1 candidates |
| S14 | Thomas Rivera | not_found |
| S15-S17 | Hospice patient; no name; unclear visit type | needs_human_review |
| S18 | Ana Lopez, routine | ok, 2026-12-17 |

`tests/test_scheduler.py` runs every row of this file, so a change to the rules that alters a result will fail a test.
Person C can reuse the `request_text` column as inputs for the LLM prompt tests.

## 6. Assumptions to confirm with the team
1. The sheet's `Week` + `Day` columns are the patient's routine pattern; a blank `Visit Cadence` means monthly.
2. "Twice a month" means the pattern week plus the week two weeks later (1st and 3rd, or 2nd and 4th). That second pattern is also a provider visit day in `provider_schedule.csv`.
3. The sheet's own `Next Routine Due` formulas are not used: they were mostly hardcoded and did not match the Week/Day pattern.
4. When an acute request hits the one-visit-per-week rule, the system reports `blocked` and leaves the decision to staff.
   About 4 in 10 acute requests are blocked on the simulated date because many patients have a routine visit that week.
5. Weeks run Monday-Sunday.

## 7. Data quality issues found in the original census
- The `Facility` column was empty; the facility name was in `Facility Address`.
- `Last Name` held dates, not names; the real last name was in `Last Name 2`.
- Placeholders `00/00/00` and `n/a` appeared in the date columns.
- Last Routine dates were Feb-May 2026 and Next Routine Due dates were hardcoded, so they could not be reused.
- Phone and email columns were empty.

## 8. Limitations
- Only the routine visit is modeled (the census also tracks cognitive, wellness and physical visit cycles).
- Visit days are inferred from patients' patterns, not from a real provider calendar.
- Travel time between facilities and visit length are ignored.
- Seeded appointments are test data, not real bookings. Thirteen acute visits on one NP1 day exist only to test the 15-visit limit.
- The scheduler suggests dates; it never books, and staff must confirm every suggestion.

## 9. Test evidence

![Scheduler tests](images/scheduler_tests.png)

Figure: tests passing, an acute request that skips a full provider day, and a misspelled name sent to human review.

## 10. Change history
- **v1.1 (data gap fix):** the tests found that 3 twice-a-month patients (P062, P064, P092) had a second visit week that was missing from `provider_schedule.csv`, so the scheduler could suggest a day the provider is not at that facility. Fixes: (1) `prepare_data.py` now adds the second visit pattern of twice-a-month patients to the provider schedule (3 rows added, 47 in total); (2) the scheduler now refuses to suggest any routine date that is not a provider visit day and returns `needs_human_review`; (3) 5 regression tests were added (72 in total).
