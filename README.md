# AAI-530_Final_Project_LLM
AI-Assisted Clinic Visit Scheduling Assistant 

AAI-530 Final Team Project - Team 3: Evelin Bustamante, Yesid Cardenas Marin, Ashley Figueroa

# Purpose


# How it works

LLM converts to JSON -> safety gate -> verify date (code) -> LLM reply -> staff confirms

![Workflow diagram](docs/workflow_diagram.png)

# Repository structure
src/        Pipeline (pipeline.py), scheduling logic (scheduler.py), data generator, CLI demo, config
data/       Synthetic CSVs (patients, providers, facilities, schedules, appointments, holidays)
docs/       Data dictionary, module contracts (contracts.md)
prompts/    Prompt v1, v2, and response-writer prompt tests
tests/      Unit tests + scenario cases + LLM test cases and results
examples/   Sample inputs, outputs, screenshots

# Setup
Python 3.10+
pip install -r requirements.txt
LLM: Claude API (Anthropic). export ANTHROPIC_API_KEY=... (optional: LLM_MODEL, default claude-haiku-5-5; PARSER_PROMPT_VERSION, default v1)
Run the demo: python src/cli.py --patient "Maria Garcia" --type acute
Run the full pipeline (stub mode, no API key): python src/pipeline.py "Mrs. Garcia needs a hospital follow-up"
Run the full pipeline with Claude: python src/pipeline.py --mode llm "Mrs. Garcia needs a hospital follow-up"
Run the evaluation (28 test cases): python src/evaluate.py --mode stub, then python src/evaluate.py --mode llm --prompt v1 (results in results/)
Run tests: python -m pytest
Model / API

Major files

Data

All data is synthetic (AI-generated, then reviewed and corrected by the team). No real patient information.

# Safety features
Emergency-sounding requests are escalated to a human
Unknown or ambiguous patients are escalated, never guessed
Code verifies every date before it is shown
Staff must confirm every booking; the tool only suggests
Disclosure line on every reply
Known limitations (TBDDD)
For the instructor: how to review
No API key is included. Without one, set the stub mode described in docs
