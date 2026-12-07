# Sample inputs and outputs

All outputs below are real runs of `python src/pipeline.py` on the synthetic data (simulated today: 2026-12-01).
Stub mode needs no API key. The Claude run was made on 2026-12-03 with `claude-haiku-5-5`, parser v1 and reply writer v1.

## Stub mode (keyword parser, template replies)

**Request:** `Mrs. Garcia just got back from the hospital`

```
[suggested | staff action: confirm_booking]
Suggested hospital follow-up visit for Maria Garcia: Thursday, December 10, 2026 with Emily Carter, NP at Sunrise Meadows Care Center.
Note: Date is 9 days out; hospital follow-up target is 7 days. Consider staff review.

AI-assisted tool: it suggests dates but never books them. Staff must review and confirm every booking.

```

**Request:** `Mr. Garcia has chest pain`

```
[emergency | staff action: escalate_now]
POSSIBLE EMERGENCY - not scheduled. Do not wait for a routine or acute visit: follow your facility's emergency protocol now (call 911 or the on-call provider).

Automated safety flag: this request was stopped before scheduling and must be handled by a person now.

```

**Request:** `Mrs. Sardothein needs a routine visit`

```
[needs_human | staff action: review]
Needs staff review: No patient found matching 'Sardothein'. Please check the name.

AI-assisted tool: it suggests dates but never books them. Staff must review and confirm every booking.

```

**Request:** `Mr. Smith needs a routine visit`

```
[needs_human | staff action: review]
Needs staff review: Could not identify the patient from 'Smith' (more than one possible match). Staff must choose the correct patient.
Possible patients: John Smith (Sunrise Meadows Care Center); Betty Smith (Bayou Pines Assisted Living); Helen Smith (Lakeside Manor); Linda Smith (Pinecrest Village).

AI-assisted tool: it suggests dates but never books them. Staff must review and confirm every booking.

```

**Request:** `Maria Garcia needs her routine visit urgently` (stub limitation: it reads every routine request as routine urgency, so the urgent + routine human-review rule cannot fire; see test case E23)

```
[already_scheduled | staff action: none]
Maria Garcia already has a routine visit on Monday, December 21, 2026 with Emily Carter, NP at Sunrise Meadows Care Center. No new booking is needed.

AI-assisted tool: it suggests dates but never books them. Staff must review and confirm every booking.

```

**Request:** `mrs garcia just got back from the hospital` (stub limitation: it only finds capitalized names; compare with the Claude run below)

```
[needs_human | staff action: review]
Needs staff review: No patient name was given; staff must identify the patient.

AI-assisted tool: it suggests dates but never books them. Staff must review and confirm every booking.

```

## Claude mode (`--mode llm`, Claude Haiku 5.5, parser v1, reply writer v1)

**Request:** `mrs garcia just got back from the hospital`

```
(aai530) ashleyfigueroa@ AAI-530_Final_Project_LLM % python src/pipeline.py --mode llm "mrs garcia just got back from the hospital"
[suggested | staff action: confirm_booking]
Suggested slot for Maria Garcia's hospital follow-up: Thursday, December 10, 2026, with Emily Carter, NP, at Sunrise Meadows Care Center. This is 9 days out, while the hospital follow-up target is 7 days, so please review before confirming.

AI-assisted tool: it suggests dates but never books them. Staff must review and confirm every booking.
```

What this shows: Claude read the lowercase, informal request that the stub could not; the date came
from the scheduler, not the model; the reply guard accepted Claude's wording because the date and
weekday match the verified facts; the 7-day warning was kept; the disclosure line was added by code.

## Demo screenshots

Screenshots in `examples/screenshots/`:

- `Suggested_Date.png`: web demo (`python src/app.py`), "Mrs. Garcia just got back from the hospital", suggested date with all seven safety checks passing.
- `Emergency_Stop.png`: web demo, "Mr. Garcia has chest pain", stopped before scheduling with the fixed emergency message.
- `Unknown_Patient_needs_human.png`: web demo, "Mrs. Sardothein needs a routine visit", unknown patient sent to staff.
- `terminal_live_run_and_results.png`: live Claude run, the evaluation summary for every version, and the test suite passing.
