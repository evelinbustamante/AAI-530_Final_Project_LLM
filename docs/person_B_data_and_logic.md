# Person B: Data and Scheduling Logic

AAI-530 Final Project, Team 3. Sections written by the Data and Core Logic role (Yesid Cardenas Marin).

## 1. Data

### 1.1 Purpose and source

The application needs structured scheduling data that the language model can read about but never has to compute from. The team started from a census-style Google Sheet that lists patients, the facility each patient lives in, the provider who covers that facility, the patient's routine pattern (for example the 3rd Monday of the month) and the visit cadence (monthly, every 2 or 3 months, twice a month, hospice). Only this structure was kept. All identifying content was replaced with fictional data, so the repository contains no real patient information.

- Patient, facility and provider names are invented.
- Facility addresses are fictional.
- Every date, including each patient's last routine visit and all upcoming appointments, was regenerated from the patient's own visit pattern around a fixed simulated date (2026-12-01). No date from the original sheet was copied.
- The generator (`src/prepare_data.py`) uses fixed random seeds, so the same files can be rebuilt at any time.

### 1.2 Files

| File | Rows | Content |
| --- | --- | --- |
| `data/patients.csv` | 100 | Patient ID, name, facility, provider, week of month, weekday, cadence, last routine date |
| `data/providers.csv` | 5 | Provider ID and name |
| `data/facilities.csv` | 10 | Facility name, fictional address, provider |
| `data/provider_schedule.csv` | 47 | Which week and weekday each provider visits each facility (includes the second visit pattern of twice-a-month patients) |
| `data/appointments.csv` | 112 | Existing scheduled visits used to check the constraints |
| `data/holidays.csv` | 8 | Holidays and a sample provider time-off block |
| `tests/scenarios.csv` | 18 | Ground-truth requests with the expected status and date |

The full column list, types and examples are in `docs/data_dictionary.md`.

### 1.3 Data quality problems found and fixed

The original sheet had an empty Facility column (the facility name was in the address column), dates stored in the Last Name column, placeholder text such as 00/00/00 and n/a in date columns, empty phone and email columns, and hardcoded "Next Routine Due" dates that did not match each patient's own week and weekday pattern. The generator drops or rebuilds all of these.

### 1.4 Seeded test scenarios

To make the rules testable, one provider day (NP1 on 2026-12-08) was filled to the limit of 15 visits with clearly labeled test appointments (`source = seeded_test_scenario`). The data also includes a holiday on Christmas Day and New Year's Day, a three-day time-off block for one provider, two patients with the same name (ambiguity), and a hospice patient.

## 2. Scheduling logic

### 2.1 Design decision

Language models are unreliable at calendar arithmetic ("the 3rd Friday of December") and at counting constraints ("no more than 15 visits that day"). For that reason the language model only reads the staff request and writes the final reply. All dates and rules are handled by deterministic Python code in `src/scheduler.py`, which also acts as an output-verification layer: the model is only given dates that the code has already validated.

### 2.2 Rules

| Rule | Value |
| --- | --- |
| Maximum visits per provider per day | 15 |
| Maximum visits per patient per week (Monday to Sunday) | 1 |
| Earliest suggested date | The day after the request |
| Hospital follow-up target | Within 7 days (warning only) |
| Holidays and provider time off | Never offered |

### 2.3 How a request is handled

1. **Find the patient.** Only a single exact match is accepted. Several matches, a different first name or a likely typo return a list of candidates for staff to choose from. Nothing is guessed.
2. **Routine visit.** If a routine visit is already scheduled, it is returned. Otherwise the date is the patient's pattern day in the month after the last routine visit plus the cadence. If that date has passed, the patient is treated as overdue and the soonest pattern date is used, with a warning. Twice-a-month patients use two pattern weeks.
3. **Acute visit or hospital follow-up.** The first date after today when the patient's provider visits the patient's facility.
4. **Constraints.** If the provider already has 15 visits that day, the day is skipped and the next provider day is tried. If the patient already has a visit that week, the request is returned as `blocked` and staff decide.
5. **Refusals.** Hospice patients, unclear visit types, unknown or ambiguous patients, requests with no available day, and routine dates that are not a provider visit day return `needs_human_review` or `not_found`, and the date is always empty. The code never books; every reply carries a reminder that staff must confirm.

The function used by the pipeline is `schedule_request(patient_name, visit_type, today, data)`. It returns one result object with the fields `status`, `patient_id`, `patient_name`, `visit_type`, `provider_id`, `provider_name`, `facility`, `date`, `reason`, `warnings`, `skipped_days`, `existing_visit`, `already_scheduled` and `candidates`.

## 3. Testing of the data and logic

The `tests/` folder contains 72 automated test cases (all passing on the author's machine; the team's full suite has 133 tests, and the screenshot in the testing appendix was taken at 67 tests, before the twice-monthly fix). They cover:

- calendar helpers (Nth weekday of a month, leap years, month wrap-around);
- routine dates for each cadence, overdue patients, missing last-visit dates and holiday shifts;
- acute and hospital follow-up requests, including the 7-day warning;
- both constraints, including the exact limit (14 versus 15 visits), cancelled visits not counting, other providers' visits not counting, and the Sunday-to-Monday week boundary;
- patient name matching (titles, "Last, First" order, extra spaces, ambiguous names, typos, unknown names);
- checks on the real data files (unique IDs, valid values, no visit on a holiday, every patient has a defined outcome, no original labels left, every appointment and every suggested routine date falls on a provider visit day);
- 18 end-to-end scenarios in `tests/scenarios.csv`, each with an expected status and date that were checked by hand against the calendar.

### 3.1 Problems found during testing and revisions made

| Problem found | Revision |
| --- | --- |
| A routine request for a patient whose routine visit was already scheduled came back as `blocked`, because the system saw the existing visit as a duplicate | A routine request now reports the existing visit (`already_scheduled = true`) instead of blocking |
| The 15-visit test scenario had used the same patients chosen as demo patients, which made demo requests fail | The generator now excludes the named demo patients from the filler appointments |
| Dates copied from the census did not match the patients' own patterns, so routine results were inconsistent | All dates are regenerated from each patient's pattern |
| The team's tests found that three twice-monthly patients (P062, P064, P092) had a second visit week missing from the provider schedule, so the scheduler could suggest a day the provider is not at that facility | The data generator now adds the second visit pattern (47 schedule rows), the scheduler refuses any routine date that is not a provider visit day, and 5 regression tests were added |

## 4. Limitations and failure modes

- **Only routine visits are modeled.** The original sheet also tracks cognitive, wellness and physical visit cycles, which are not scheduled here.
- **Visit days are inferred from patient patterns**, not from a real provider calendar.
- **Travel time, visit length and provider capacity beyond a visit count are ignored.**
- **The weekly rule can block urgent care.** On the simulated date about 4 in 10 acute requests are blocked because the patient already has a routine visit that week. The system does not search for another week, so a person must decide.
- **Name matching is simple.** It handles common typos but can fail on unusual spellings, nicknames, or names with more than two parts.
- **Test appointments are not real bookings.** The simulated date is fixed, so the demo does not follow the real clock.
- **Hospice patients** are always sent to staff because their routine cadence is not defined in the data.

## 5. Privacy, bias and responsible use (author's ethics topic)

**Privacy.** Scheduling data for real patients is sensitive health information. This project uses only synthetic names, facilities and dates, and the raw census file is not committed to the repository. A real deployment would need a HIPAA-compliant environment, a business associate agreement with any hosted model provider, or a locally hosted model, along with access controls and audit logs. Even in the synthetic dataset, the team treated visit dates as identifying, which is why every date was regenerated instead of shifted.

**Bias.** The scheduling rules treat every patient the same way and do not use age, sex, diagnosis or insurance to rank patients. The main bias risk is in name matching. The synthetic names are drawn from a short list of common English names, and the typo matching favors common spellings, so patients with uncommon or non-English names could be sent to human review more often or be matched incorrectly. A real system should be tested with a diverse name set and report review rates by group. Hospice patients are also excluded from automation, which is a deliberate safety choice but also means they receive less automated support.

**Overreliance and patient safety.** A wrong or delayed date can mean missed care. For this reason the code never books, every reply is labeled as a suggestion, ambiguous or unsafe cases are returned to staff, and blocked requests explain exactly which rule caused the block. The scheduler does not handle emergencies; those must be escalated by the language-model step and by staff immediately.

## 6. How AI was used in this part

I used Claude (Anthropic) throughout my part of the project: to plan the hybrid design (the language model handles language, while code computes and checks dates and rules), to generate the synthetic data script, the scheduling module, the command-line demo and the unit tests, to draft documentation, and to guide me through Git and GitHub. I did not treat the output as correct on its own. I ran the test suite on my own computer each time the code changed (67, then 72, then 133 passing tests across the team's code), ran the command-line demo and compared its results with the expected scenario results, and checked the expected dates against a calendar. I also reviewed my teammates' pipeline pull request and the module contracts, checking that they call my scheduler correctly and handle every status it can return. Testing exposed real problems: the first version blocked a routine request for a patient who already had that visit scheduled, and our team's tests found that three twice-monthly patients had a second visit day missing from the provider schedule, so the scheduler could suggest a day the provider is not at the facility. We fixed the data generator, added a guard so the scheduler never suggests a date that is not a provider visit day, and added regression tests. I followed Claude's advice to keep all date logic out of the language model and to keep the data in CSV files instead of a database. I take responsibility for the final code and data.

## 7. Recommendations for future improvement

- Connect to a real provider calendar and include vacations, visit length and travel time between facilities.
- Add the cognitive, wellness and physical visit cycles.
- Let a blocked acute request propose the next unblocked week for staff to approve.
- Store confirmed bookings and add an audit log.
- Improve name matching with phonetic and nickname handling and test it on a diverse name set.
- Move from fixed simulated dates to the real calendar and connect with a clinical record system.
