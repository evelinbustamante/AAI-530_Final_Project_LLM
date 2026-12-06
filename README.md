# AAI-530_Final_Project_LLM
AI-Assisted Clinic Visit Scheduling Assistant 

AAI-530 Final Team Project - Team 3: Evelin Bustamante, Yesid Cardenas Marin, Ashley Figueroa

# Purpose
When clinical staff schedules provider visits at skilled nursing and assisted living facilities, they have to match each request to a day the right provider is on site, while taking into account the patient's routine, holidays, time off, and two limits: one visit per patient per week and 15 visits per provider per day.

This tool allows staff to type a request in plain language ("Mrs. Garcia just got back from the hospital") and gets a suggest date with evidence behind it.  The language model reads and writes, code does all the math, dates, and checking. The tool only suggests, staff confirms every booking. 


# How it works

LLM converts to JSON -> safety gate -> verify date (code) -> LLM reply -> staff confirms

![Workflow diagram](docs/workflow_diagram.png)

# Repository structure
```
src/        Pipeline, scheduler, LLM client, data generator, CLI and web demo
data/       Synthetic CSVs (patients, providers, facilities, schedules, appointments, holidays)
docs/       Data dictionary, module contracts, and documentation for each role
prompts/    Prompt v1, v2, and reply-writer prompts
tests/      Unit tests, scenario cases, LLM test cases and results
examples/   Sample inputs, outputs, screenshots
```
# Setup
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

# Model / API
The parser and reply writer use the Claude API (Claude Haiku 5.5, default
claude-haiku-5-5). Set ANTHROPIC_API_KEY to use it. No key is included in the
repo. Without one, the pipeline runs in stub mode with a keyword-based parser and
template replies, so everything can be run and tested offline.


# Data
All data is synthetic: names, facilities and dates are fictional, and every date
is generated around a fixed simulated "today" of 2026-12-01. No real patient
information. See docs/data_dictionary.md.

# Safety features
Emergency-sounding requests are escalated to a human
Unknown or ambiguous patients are escalated, never guessed
Code verifies every date before it is shown
Staff must confirm every booking; the tool only suggests
Disclosure line on every reply
Known limitations (TBDDD)
For the instructor: how to review
No API key is included. Without one, set the stub mode described in docs

# How to Review
1. pip install -r requirements.txt
2. python -m pytest          (all tests should pass)
3. python src/app.py         (no API key needed)
4. Try: "Mrs. Garcia just got back from the hospital", or, "Mr. Garcia has chest pain", or, 
   "Mr. Smith needs a routine visit"
