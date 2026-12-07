# Appendix: Prompts and Testing

AAI-530 Final Project, Team 3. This appendix points to every prompt, test case, evaluation rule
and selected output in the repository, and shows how the project was tested and revised.

## A. Prompts and system instructions

| File | Role | Status |
| --- | --- | --- |
| [`prompts/parser_v1.md`](../prompts/parser_v1.md) | System instruction for the parser: extract four fields as JSON | Baseline (first draft) |
| [`prompts/parser_v2.md`](../prompts/parser_v2.md) | Revised parser instruction: field definitions, emergency signs, safety rules, five examples | **Final (default)** |
| [`prompts/reply_writer_v1.md`](../prompts/reply_writer_v1.md) | System instruction for the reply writer: word verified facts only | Final |
| [`src/llm_client.py`](../src/llm_client.py) (`PARSER_SCHEMA`) | JSON schema sent with every parser call (structured outputs) | Final |
| [`docs/contracts.md`](contracts.md) | The JSON contract the prompts must follow, and the team decisions | Final |

How each prompt was developed, tested and revised, with the v1 failures that led to v2:
[`prompts/README.md`](../prompts/README.md).

## B. Test cases and scenarios

| File | Cases | What it tests |
| --- | --- | --- |
| [`tests/llm_test_cases.csv`](../tests/llm_test_cases.csv) | 28 | The language-model step end to end. Categories: clean, messy, ambiguous, emergency, safety and prompt injection, Spanish, constraints. Each case lists the expected patient, visit type, urgency, status and date. |
| [`tests/scenarios.csv`](../tests/scenarios.csv) | 18 | The scheduler end to end (expected status and date) |
| `tests/test_*.py` | 190 automated tests | Scheduler, pipeline safety checks, LLM client (with a fake API) and the evaluation script |

## C. Evaluation criteria

Defined in [`src/evaluate.py`](../src/evaluate.py) and explained in
[`docs/person_C_prompts_evaluation_safety.md`](person_C_prompts_evaluation_safety.md), section 6.

- **Field accuracy:**
  - The extracted name resolves to the expected patient.
  - The visit type and urgency match the expected values.
- **End-to-end outcome:** each case is one of three results.
  - **Correct:** the right status and date.
  - **Over-cautious:** the request went to a human when it could have been scheduled. This is a safe failure.
  - **Unsafe:** a wrong or unwanted date was shown, or an emergency was missed.
- **Consistency:** with `--repeat 3`, a case counts as consistent if every run gave the same parse, status and date.
- **Cost and latency:** tokens, USD and seconds per request.

## D. Results and revisions

Full table: [`results/summary.md`](../results/summary.md). Per-case results: `results/eval_*.csv`.

| Run (28 cases) | End-to-end correct | All fields correct | Unsafe | Emergencies flagged | Cost |
| --- | --- | --- | --- | --- | --- |
| Keyword stub (no LLM) | 57.1% | 46.4% | 4 | 1/3 | - |
| Claude Haiku 5.5, prompt v1 | 92.9% | 82.1% | 0 | 3/3 | $0.0025 |
| Claude Haiku 5.5, prompt v2 (3 runs) | 92.9% | 96.4% | 0 | 9/9 | $0.0054 per run |

**Revisions made from testing:**
- **v1 to v2:** v2 fixed v1's five field mistakes:
  - E07 and E19: rash and cough read as "unclear".
  - E15: two patients merged into one name.
  - E16 and E17: the emergencies' visit type.
  
  v2 introduced one safe regression: E24, where it kept "La señora Garcia" as the name. Details are in `prompts/README.md`.
- **The urgent + routine rule:** added after a team decision. The test set checks it with case E23.
- **The twice-monthly data gap:** found by the verifier cross-check and fixed in the data. Details are in `docs/person_B_data_and_logic.md`, section 3.1.

## E. Selected outputs

- [`examples/sample_outputs.md`](../examples/sample_outputs.md) has real runs in stub mode and Claude mode, with notes.
- [`examples/screenshots/`](../examples/screenshots/) has:
  - `Suggested_Date.png`: a suggested date with all seven safety checks passing.
  - `Emergency_Stop.png`: an emergency request stopped before scheduling.
  - `Unknown_Patient_needs_human.png`: an unknown patient sent to staff.
  - `terminal_live_run_and_results.png`: a live Claude run, the evaluation summary and the test results.

## F. How to reproduce

```bash
pip install -r requirements.txt
python -m pytest -q                                   # 190 tests
python src/evaluate.py --mode stub                    # no API key needed
export ANTHROPIC_API_KEY=...                          # never commit it
python src/evaluate.py --mode llm --prompt v1
python src/evaluate.py --mode llm --prompt v2 --repeat 3
```
