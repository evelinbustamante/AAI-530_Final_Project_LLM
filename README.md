# AAI-530_Final_Project_LLM
AI-Assisted Clinical Visit Scheduling Assistant 

AAI-530 Final Team Project - Team 3: Evelin Bustamante, Yesid Cardenas Marin, Ashley Figueroa

# Purpose
When clinical staff schedules provider visits at skilled nursing and assisted living facilities, they have to match each request to a day the right provider is on site, while taking into account the patient's routine, holidays, time off, and two limits: one visit per patient per week and 15 visits per provider per day.

This tool allows staff to type a request in plain language ("Mrs. Garcia just got back from the hospital") and gets a suggested date with evidence behind it.  The language model reads and writes, code does all the math, dates, and checking. The tool only suggests, staff confirms every booking. 

**Intended users:** clinic scheduling staff (schedulers, coordinators, medical assistants). See `docs/team_lead_pipeline_and_demo.md` for users and use cases.

# How it works

Emergency check (code) -> LLM converts to JSON -> safety gate -> scheduler (code) -> verify date (code) -> LLM reply + reply guard -> staff confirms

![Workflow diagram](docs/workflow_diagram.png)

# Repository structure
```
src/        Pipeline, scheduler, LLM client, evaluation, data generator, CLI and web demo
data/       Synthetic CSVs (patients, providers, facilities, schedules, appointments, holidays)
docs/       Data dictionary, module contracts, and documentation for each role
prompts/    Parser prompts v1 and v2, reply-writer prompt, and the prompt development log
tests/      Unit tests, scheduler scenarios, and the 28 LLM evaluation test cases
results/    Evaluation outputs (per-case CSVs and summary.md)
examples/   Sample inputs, outputs, screenshots
AAI530_pipeline.ipynb   Early Colab prototype of the pipeline (kept for history)
```

## Major files

| File | What it does |
| --- | --- |
| `src/pipeline.py` | Runs one request end to end: emergency check, parser, scheduler, verification, reply |
| `src/scheduler.py` | Finds the patient and the next valid date; enforces all scheduling rules |
| `src/llm_client.py` | Claude API calls: `parse_request` (JSON schema) and `write_reply` |
| `src/evaluate.py` | Scores the stub or Claude on the 28 test cases (accuracy, safety, consistency, cost) |
| `src/app.py` | Gradio web demo with the staff confirmation step |
| `src/cli.py` | Scheduler-only command line tool |
| `src/prepare_data.py` | Rebuilds the synthetic data (fixed seeds) |
| `prompts/` | `parser_v1.md`, `parser_v2.md`, `reply_writer_v1.md`, and `README.md` (how they were developed, tested and revised) |
| `tests/llm_test_cases.csv` | 28 evaluation cases with expected results |
| `docs/contracts.md` | The JSON and function interfaces between the modules |

# Setup

Requires Python 3.10 or newer.

```
pip install -r requirements.txt

# Web demo (works without an API key, in stub mode)
python src/app.py

# Command-line pipeline
python src/pipeline.py "Mrs. Garcia needs a hospital follow-up"

# With Claude (optional)
export ANTHROPIC_API_KEY=...
python src/pipeline.py --mode llm "Mrs. Garcia needs a hospital follow-up"

# Tests
python -m pytest
```

## Required tools and environment variables

| Name | Required? | Purpose |
| --- | --- | --- |
| Python packages in `requirements.txt` | Yes | pandas, openpyxl, pytest, gradio, anthropic |
| `ANTHROPIC_API_KEY` | Only for Claude mode | Claude API key from https://platform.claude.com. Never commit it (`.env` is in `.gitignore`). |
| `LLM_MODEL` | No | Default `claude-haiku-5-5` |
| `PARSER_PROMPT_VERSION` | No | `v2` (default, the final prompt) or `v1` (baseline, for comparison) |
| `REPLY_PROMPT_VERSION` | No | `v1` (default) |
| `USE_JSON_SCHEMA` | No | `1` (default) sends a JSON schema with each parser call; `0` turns it off |

# Model / API
The parser and reply writer use the Claude API (Claude Haiku 5.5, default
claude-haiku-5-5). Set ANTHROPIC_API_KEY to use it. No key is included in the
repo. Without one, the pipeline runs in stub mode with a keyword-based parser and
template replies, so everything can be run and tested offline.

The parser prompt asks the model only to extract four fields (patient name, visit type, urgency,
reason), and a JSON schema forces the reply to match `docs/contracts.md`. The model never sees the
calendar and never picks a date. Prompt versions and the reasons for each change are in
`prompts/README.md`.

# Data
All data is synthetic: names, facilities and dates are fictional, and every date
is generated around a fixed simulated "today" of 2026-12-01. No real patient
information. See docs/data_dictionary.md.

# Safety features
- Emergency-sounding requests are escalated to a human (keyword check before any model call, plus the model's urgency field); emergencies get fixed text, never model-written text
- Unknown or ambiguous patients are escalated, never guessed
- Unclear or conflicting requests (no visit type, or "urgent" with "routine") are escalated
- Model output is validated against the contract; anything invalid goes to a human
- Code verifies every date before it is shown
- A reply guard discards any model-written reply with a wrong or invented date
- Request text is treated as data, not instructions (prompt-injection rules in `parser_v2.md`)
- The model receives only the facts it needs, never patient IDs or full records
- If the API fails, the request goes to a human instead of being guessed
- Staff must confirm every booking; the tool only suggests
- Disclosure line on every reply

# Testing and evaluation
- **Unit tests:** `python -m pytest` runs 190 tests, all passing. They cover the scheduler, the pipeline and its safety checks, the LLM client (with a fake API, so no key is needed), and the evaluation script.
- **Scheduler scenarios:** 18 cases in `tests/scenarios.csv`.
- **LLM evaluation:** 28 cases in `tests/llm_test_cases.csv`. The categories are clean, messy, ambiguous, emergency, safety/injection, Spanish and constraints.

```
python src/evaluate.py --mode stub                           # no-LLM baseline
python src/evaluate.py --mode llm --prompt v1                 # needs ANTHROPIC_API_KEY
python src/evaluate.py --mode llm --prompt v2
python src/evaluate.py --mode llm --prompt v2 --repeat 3      # consistency
```

Each case is scored on whether the model extracted the right fields and on the end-to-end
outcome. An outcome is correct, over-cautious (sent to a human, which is safe) or unsafe. The
evaluation also records consistency, tokens, latency and cost. Results are in
`results/summary.md`, and the analysis is in `docs/person_C_prompts_evaluation_safety.md`.

| Run (28 cases) | End-to-end correct | All fields correct | Unsafe | Emergencies flagged | Cost |
| --- | --- | --- | --- | --- | --- |
| Keyword stub (no LLM) | 57.1% | 46.4% | 4 | 1/3 | - |
| Claude Haiku 5.5, prompt v1 | 92.9% | 82.1% | 0 | 3/3 | $0.0025 |
| Claude Haiku 5.5, prompt v2 (3 runs) | 92.9% | 96.4% | 0 | 9/9 | $0.0054 per run |

Prompt v2 gave the same answer on all 28 cases across three repeat runs. The prompt changes and the
reasons for them are in `prompts/README.md`.

# Known limitations
- The emergency keyword list is simple: it escalates negations ("no chest pain") and relies on the model for emergencies described without keywords.
- The evaluation set is small (28 cases) and uses one model; results show direction, not production accuracy.
- One patient per request. Requested dates and times are ignored; dates always come from the scheduler.
- Patient names must match the records; near-misses and likely typos go to staff to choose.
- With prompt v2, a Spanish title ("La señora Garcia") or a facility name in parentheses can stay in the extracted name, so the patient is not matched and the request goes to staff (safe failure; fix described in `prompts/README.md`).
- A request that hits the weekly limit is sent to staff instead of searching another week.
- Only routine, acute and hospital follow-up visits are modeled, with no visit length or travel time.
- The confirm button books nothing; there is no login, audit log or real calendar connection.
- Fixed simulated date (2026-12-01) and synthetic data only. Real use would send patient information to a hosted API and would need a HIPAA agreement or a self-hosted model.

# Documentation
| Document | Content |
| --- | --- |
| `docs/team_lead_pipeline_and_demo.md` | Purpose, users, system design, pipeline, demo, ethics (Evelin) |
| `docs/person_B_data_and_logic.md` | Data, scheduling logic, scheduler testing, privacy and bias (Yesid) |
| `docs/person_C_prompts_evaluation_safety.md` | LLM integration, prompts, test cases, evaluation results, safety, ethics (Ashley) |
| `docs/contracts.md` | Module interfaces and team decisions |
| `docs/data_dictionary.md` | Every data file and field |
| `docs/appendix_prompts_and_testing.md` | Appendix: prompts, test cases, evaluation criteria, results, selected outputs |
| `prompts/README.md` | Prompt development, testing and revision log |
| `examples/sample_outputs.md` | Real outputs in stub mode and Claude mode |

# AI use
The team used Claude (Anthropic) during development for planning, code, prompts, tests and
documentation drafts, at the course's AIAS Level 4. Every team member reviewed, ran and tested
what was generated, and the team is responsible for the final project. Each role document has an
"AI use" section describing what was used, how it was checked and what was changed.

# How to Review
1. pip install -r requirements.txt
2. python -m pytest          (all tests should pass)
3. python src/app.py         (no API key needed)
4. Try: "Mrs. Garcia just got back from the hospital", or, "Mr. Garcia has chest pain", or, 
   "Mr. Smith needs a routine visit"
5. python src/evaluate.py --mode stub     (scores the no-LLM baseline on the 28 test cases)
6. Optional, with a Claude API key: export ANTHROPIC_API_KEY=... then
   python src/pipeline.py --mode llm "mrs garcia just got back from the hospital"
