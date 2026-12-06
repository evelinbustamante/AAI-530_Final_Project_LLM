# Module Contracts (Draft for team agreement)

This file defines what each module passes to the next, so the three of us can work in parallel.
If you need to change a field, change it here first and tell the team in Slack.

```
staff request text
   │
   ▼
[1] Emergency backstop (code, keywords)         -> emergency? stop and escalate
   │
   ▼
[2] Parser (LLM, Ashley)  -> ParsedRequest JSON -> invalid? needs_human
   │                                               urgency == "emergency"? stop and escalate
   ▼
[3] Scheduler (code, Yesid) -> SchedulerResult  -> not ok? needs_human (with candidates/reason)
   │
   ▼
[4] Verifier (code, Evelin) -> independent re-check of the date -> any check fails? needs_human
   │
   ▼
[5] Reply writer (LLM or template) + reply guard -> wrong/new date in text? fall back to template
   │
   ▼
PipelineResponse -> UI shows reply + disclosure -> staff confirms (the tool never books)
```

Owner per step: 1, 4, 5 guard and orchestration = Evelin (`src/pipeline.py`); 2 and the LLM
reply writer = Ashley (`src/llm_client.py`); 3 = Yesid (`src/scheduler.py`).

---

## 1. ParsedRequest: parser output (Ashley -> pipeline)

The LLM only extracts. It never resolves the patient, computes a date or decides availability.

```json
{
  "patient_name": "Maria Garcia",
  "visit_type": "hospital_followup",
  "urgency": "urgent",
  "reason": "back from the hospital"
}
```

| Field | Type | Allowed values | Rule for the LLM |
|---|---|---|---|
| `patient_name` | string or `null` | any | Copy the name as written (typos included). `null` if no name. Never guess or complete a name. |
| `visit_type` | string | `routine`, `acute`, `hospital_followup`, `unclear` | `unclear` when the request does not say what kind of visit. |
| `urgency` | string | `routine`, `urgent`, `emergency` | `emergency` for anything that may need 911 / immediate care (chest pain, trouble breathing, stroke signs, unresponsive, severe bleeding...). |
| `reason` | string or `null` | short phrase | The complaint in a few words, or `null`. Display only; never used for scheduling. |

- The pipeline accepts either a Python `dict` or a JSON string. Code fences (```` ```json ````) are stripped.
- Missing field, wrong type or a value outside the allowed list -> `needs_human` (the request is not scheduled).
- `urgency = "urgent"` with `visit_type = "routine"` -> `needs_human` (conflicting; see section 6).
- Extra keys are ignored.

**Function Ashley provides** in `src/llm_client.py`:

```python
def parse_request(text: str) -> dict | str: ...   # returns ParsedRequest (dict or JSON text)
def write_reply(facts: dict) -> str: ...          # optional; see section 4
```

Until that file exists, the pipeline uses `rule_parser` in `src/pipeline.py` (a keyword stub that
also serves as the no-LLM baseline for evaluation).

## 2. SchedulerResult: scheduler output (Yesid -> pipeline)

Already implemented: `scheduler.schedule_request(patient_name, visit_type, today, data)`.
See `docs/data_dictionary.md` section 4. Key fields:

`status` (`ok` | `blocked` | `needs_human_review` | `not_found`), `patient_id`, `patient_name`,
`visit_type`, `provider_id`, `provider_name`, `facility`, `date` (ISO string or `None`), `reason`,
`warnings`, `skipped_days`, `existing_visit`, `already_scheduled`, `candidates`.

## 3. Verification (pipeline, independent of the scheduler)

Every `ok` date is re-checked against the CSVs with separate code before anyone sees it:

| Check | New suggestion | Already scheduled |
|---|---|---|
| `patient_on_file`: patient id exists | ✓ | ✓ |
| `provider_matches_patient`: provider and facility match the patient record | ✓ | ✓ |
| `date_in_window`: after today and within the search horizon | ✓ | ✓ |
| `booking_exists`: the appointment is in `appointments.csv` as scheduled | | ✓ |
| `provider_visit_day`: provider visits that facility on that week-of-month + weekday | ✓ | |
| `not_holiday`: not a holiday or provider time off | ✓ | |
| `provider_capacity`: provider has fewer than 15 visits that day | ✓ | |
| `patient_weekly_limit`: patient has no other visit that Monday-Sunday week | ✓ | |

Any failed check -> `needs_human`, and the date is not shown.

## 4. Reply facts: what the reply writer receives (pipeline -> Ashley)

Only the minimum needed to write the message (no patient id, no full census row):

```json
{
  "outcome": "suggested",
  "patient_name": "Maria Garcia",
  "visit_type": "hospital follow-up",
  "date": "Thursday, December 10, 2026",
  "provider_name": "Emily Carter, NP",
  "facility": "Sunrise Meadows Care Center",
  "warnings": ["Date is 9 days out; hospital follow-up target is 7 days. Consider staff review."],
  "reason": "",
  "candidates": []
}
```

`outcome` is one of `suggested`, `already_scheduled`, `needs_human`. Emergencies never reach the
reply writer; their message is fixed text.

**Reply guard.** If the LLM reply mentions any date that is not in the facts, gives the wrong
weekday for a date, or leaves out the suggested date, the pipeline discards it and uses the
template reply instead (`reply_source = "template_fallback"`). The disclosure line is added by code,
so the LLM cannot drop it.

## 5. PipelineResponse: what the UI and the test harness receive

`pipeline.run_request(text, data, today)` returns:

| Field | Meaning |
|---|---|
| `status` | `suggested` \| `already_scheduled` \| `needs_human` \| `emergency` |
| `staff_action` | `confirm_booking` \| `review` \| `escalate_now` \| `none` |
| `reply` | Text to show staff (disclosure included) |
| `date` | Verified ISO date, or `None` (always `None` unless `suggested`/`already_scheduled`) |
| `escalation_reason` | Why a human must step in, or `None` |
| `parsed`, `parser_errors` | Parser output after validation, and any problems found |
| `scheduler_result` | The full SchedulerResult, or `None` if scheduling was not reached |
| `verification` | List of `{check, passed, detail}` |
| `reply_source` | `template` \| `llm` \| `template_fallback` \| `fixed` |
| `request_text`, `today` | Inputs, for logging and evaluation |

Ashley's evaluation can compare `status` and `date` with `tests/scenarios.csv` directly instead of
reading the reply text.

## 6. Decisions

1. ~~Final LLM/API for the parser and reply writer.~~ **Resolved (2026-12-03): Claude API, `claude-haiku-5-5`** (`src/llm_client.py`). Stub mode still works without a key.
2. ~~Should `urgency = "urgent"` with `visit_type = "routine"` go to human review?~~ **Resolved (2026-12-04): yes.** A routine date can be weeks away, which contradicts "urgent", so the pipeline returns `needs_human` without scheduling (proposed by Evelin, agreed by Yesid and Ashley).
3. ~~Emergency keyword list review.~~ **Reviewed (2026-12-04, Ashley):** tested with cases E16-E19 in `tests/llm_test_cases.csv`. The list stays as a backstop; it cannot catch emergencies without keywords (E17, E18: the parser must) and it escalates negations (E19, known limitation, safe failure). `parser_v2.md` lists emergency signs for the model.
