# Team Lead: Purpose, Users, System Design and Demo

AAI-530 Final Project, Team 3. Sections written by the Team Lead and Integration role (Evelin Bustamante).


## 1. Purpose

In a skilled nursing and assisted living, providers rotate through several different facilities. Every time a patient needs to be seen, a staff member has to find a day when the right provider is actually on site, while respecting the patient's routine visits (like "3rd Monday"), holidays, and provider time off. In our case we also have two limits: one visit per patient per week and 15 visits per provider per day. Today that means checking a census sheet by hand. It is slow, and a wrong date can mean missed care.

This project is an AI-assisted scheduling tool. A staff member types a request the way they would say it to a coworker ("Mrs. Garcia just got back from the hospital") and gets back a suggested date, a plain explanation, and the evidence behind it. When the tool cannot be sure, it hands the request to a person and gives reasoning for human escalation.

Three principles shaped the design:

- **The tool suggests. People decide.** It never books anything. Staff confirm every booking.
- **The LLM handles language. Code handles anything that must be kept deterministic.** The model reads the request and writes the reply. All dates and rules come from code to limit chances of hallucination from deterministic tasks. 
- **Unclear means a human.** Unknown patients, ambiguous names, unclear visit types, conflicting requests (urgent but routine), blocked requests and emergency-sounding requests are sent to a person, never guessed.

## 2. Users

### 2.1 Who uses it

**Primary users: clinic scheduling staff** (schedulers, coordinators, medical assistants) who field requests from nurses, families and facility staff all day. They are not technical, they are busy, and they are accountable for the result.

**Other people who see it:** providers and clinic leads (who depend on the schedule being right), and, for this course, the instructor and teammates who review the system.

### 2.2 What staff need, and how the tool meets it

| What staff need | How the tool meets it |
| --- | --- |
| Type a request in plain language, with typos and shorthand | An LLM parser reads free text and extracts the patient, visit type and urgency |
| A date they can trust | Code computes the date and a separate verifier re-checks it before it is shown |
| To know why, not just when | The interface shows the status, the next step for staff, and each safety check |
| Never to be silently wrong | Anything uncertain is escalated with a reason instead of guessed |
| To stay in charge | The tool only suggests. Staff confirm each booking |
| Emergencies handled immediately | Emergency language stops the request and shows fixed text, with no scheduling |

### 2.3 What users do not get

It does not book, replace staff judgment, handle emergencies itself, or model travel time or visit length. These limits are listed in Section 8.

## 3. How someone uses it

A staff member opens the demo and types a request. Three typical outcomes:

1. **A suggested date.** "Mrs. Garcia just got back from the hospital." The tool identifies the patient, finds the next available day her provider is at her facility, verifies it, and replies with a suggested date (Thursday, December 10, 2026), any warnings (for example, a hospital follow-up target of 7 days), and a reminder to confirm. Staff review the checks and click **Staff confirms**.
2. **An emergency stop.** "Mr. Garcia has chest pain." The request stops before any scheduling. Staff see a fixed message that a human must act now as this could be a medical emergency. 
3. **Needs a human.** "Mrs. Sardothein needs a routine visit" (no patient by that name in the data). The tool does not guess. It tells staff it couldn't find the patient and asks them to check the name.

## 4. System design

### 4.1 Design decision

Language models are good with messy human language and unreliable with calendar math and counting rules. So the system is split in two. My job was to connect the pieces so that no date reaches staff unless code has verified it.

### 4.2 The pipeline

The module contracts in `docs/contracts.md` define what each step hands to the next, so the three of us could build in parallel.

| Step | What it does | Owner |
| --- | --- | --- |
| 1. Emergency backstop (code) | Keyword check for emergency language. A match stops the request. | Evelin |
| 2. Parser (LLM) | Turns the request into JSON: `patient_name`, `visit_type`, `urgency`, `reason`. It only extracts. | Ashley |
| 3. Scheduler (code) | Finds the patient and the next valid date, and enforces the rules. | Yesid |
| 4. Verifier (code) | Re-checks the date independently against the data files. Any failed check sends the request to a human. | Evelin |
| 5. Reply writer (LLM or template) + reply guard | Writes the message. The guard discards it if it contains a wrong or new date. | Ashley (writer), Evelin (guard) |
| 6. Demo interface | Shows the reply and the evidence. Staff confirm. | Evelin |

```mermaid
flowchart TD
    A[Staff types a request] --> B[1. Emergency check - code]
    B --> C[2. Parser - LLM]
    C --> D[3. Scheduler - code]
    D --> E[4. Verifier - code]
    E --> F[5. Reply writer - LLM or template, plus guard]
    F --> G[Staff confirm. Nothing is booked.]
    B -->|emergency| H[Human review]
    C -->|invalid output or urgent + routine conflict| H
    D -->|unknown or ambiguous patient, blocked or unclear| H
    E -->|failed check| H
```

The pipeline lives in `src/pipeline.py`, with entry point `pipeline.run_request(text, data, today)`. Every request returns one `PipelineResponse` with these key fields: `status` (`suggested`, `already_scheduled`, `needs_human` or `emergency`), `staff_action`, `reply`, `date`, `escalation_reason` and `verification`. The date is always empty unless the status is `suggested` or `already_scheduled`.

Until the LLM parser existed, a keyword-based stub parser (`rule_parser`) ran the pipeline. It still serves as the no-LLM baseline for evaluation and lets anyone run the project without an API key.

## 5. Verification and safety layers

**Independent date verification.** After the scheduler returns a date, separate code re-checks it: the patient exists, the provider and facility match, the date is in the future and within the search window, the provider visits that facility that day, it is not a holiday or time off, the provider has fewer than 15 visits, and the patient has no other visit that week. One failed check means the date is never shown.

**Reply guard.** If the LLM's reply mentions a date that is not in the facts it was given, gives the wrong weekday, or omits the suggested date, the pipeline discards it and uses a template reply. The disclosure line is added by code, so the model cannot drop it.

**Emergency handling.** Emergency language is checked twice: by a keyword backstop before any model is called, and by the parser's `urgency` field. Either one stops the request and shows fixed text. Emergencies never reach the reply writer.

**Conflicting requests.** If the parser returns `urgency = "urgent"` with `visit_type = "routine"`, the pipeline stops before scheduling and sends the request to a person. A routine date can be weeks away, which contradicts “urgent”, so in a healthcare setting a human decides whether the patient needs an acute visit instead. This was a team decision (see docs/contracts.md, section 6).

**Minimum necessary data.** The reply writer receives only what it needs (name, visit type, date, provider, facility, warnings, reason), not patient IDs or full census rows.

## 6. Demo interface

`src/app.py` is a small web app built with Gradio. Run it with `python src/app.py` from the repo root. It works without an API key in stub mode.

| Part of the screen | Why it is there |
| --- | --- |
| Request box with example requests | Lets anyone try it in seconds |
| **Suggestion** | The reply in plain language, with the disclosure line |
| **Status and next step** | Whether staff should confirm, review, or act now, plus the reason when a human is needed |
| **Safety checks on the date** | Each check with a pass or fail mark, so staff see the evidence instead of trusting it |
| **Staff confirms** button | Makes the human decision an explicit step. In this demo it books nothing. |
| Footer: synthetic data, AI-assisted suggestion | Transparency about what the user is looking at |

**What the demo adds:** it makes the safety design visible (an emergency stop, a verified date with its checks, a "needs a human" result with a reason), it lets reviewers try the system in under a minute, and it runs the same code path the evaluation measures.


## 7. Testing

I started with a notebook version of the pipeline using placeholder pieces and ran three requests to see each path work:

| Request | Result |
| --- | --- |
| "Mrs. Garcia needs a hospital follow-up" | Suggested Thursday, December 10, 2026, with a request to confirm |
| "Mr. Garcia has chest pain" | Stopped as an emergency before any scheduling |
| "Mrs. Sardothein needs a routine visit" | Sent to a human because the patient could not be identified |

The full test suite has 190 tests, all passing: 72 for the scheduler (including 18 end-to-end scenarios) and the rest for the pipeline and LLM client.

Team testing found a real data gap: three twice-monthly patients had a second visit week missing from the provider schedule, so the scheduler could suggest a day the provider is not at that facility. The verifier caught it and sent the request to a human, and Yesid fixed the data and added a guard in the scheduler.

## 8. Limitations

- The emergency keyword list is simple. It can miss unusual phrasings and flag harmless ones.
- The stub parser is a baseline, not a product. Real requests will be messier.
- The reply guard checks dates. It does not check every other statement in an LLM reply, so the template fallback is the safe default.
- The confirm button books nothing. There is no login, audit log or connection to a real calendar or record system.
- The demo uses a fixed simulated date (2026-12-01) and synthetic data.
- It handles one request at a time.
- A request that hits the weekly limit comes back as blocked and does not search another week, so a person decides.
- Only routine visit cycles are modeled. The original census also tracked cognitive, wellness and physical visit cycles, which are not scheduled here.
- Patient names must match exactly. Near-misses and likely typos are sent to staff to choose from.

## 9. Ethics: transparency and human oversight

**Transparency.** Staff should always know they are looking at an AI-assisted suggestion, and why it says what it says. The disclosure line is added by code on every reply, so the model cannot leave it out. The interface shows the status, the next step and the list of checks next to the date, so nothing depends on trusting the model's wording. We also say plainly that all data in the demo is synthetic.

**Human oversight.** A person makes every decision that matters. The tool never books, staff confirm each suggestion, and anything unclear, unknown, ambiguous, blocked or emergency-related goes to a person with the reason attached. Emergencies get fixed text, not model-written text, because that is a moment where a person has to act, not read a paragraph.

**The risk to watch: rubber-stamping.** A confirm button can get clicked without looking. The design works against this by putting the evidence beside the button and refusing to show a date that failed verification. A real deployment should also track how often staff change or reject suggestions, to catch overreliance early.

## 10. How AI was used in this part

I used Claude (Anthropic) throughout my part of the project, as a drafting partner rather than the author. It helped me build my first working version of the pipeline in a notebook, debug any issues and it helped me to build out the demo interface. I never treated the generated output as correct on its own, I would run and check the result myself. When Claude built out the code for the demo, I compared it with our module contracts and corrected how the pipeline function is called to match. I read my teammates pull requests and notes before merging, and anything I was curious about I would follow up with questions for Claude. Claude was able to help me understand confusing tasks, build out functional code fast, and improve my understanding of the tasks at hand. 


## 11. Recommendations for future improvement

- Test the emergency detection on a larger, more varied set of phrasings and report precision and accuracy.
- Let staff pick from candidate names when a patient is ambiguous, instead of only being told to review.
- Replace the demo's confirm button with a real confirmation flow that records who confirmed what and when.
- Add an audit log of every request, suggestion, check result and staff decision.
- Track how often staff change or reject suggestions.
- Connect to a real provider calendar and move from the fixed simulated date to the real clock.
