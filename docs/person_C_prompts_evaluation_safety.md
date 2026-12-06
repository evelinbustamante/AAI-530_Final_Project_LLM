# Person C: LLM Integration, Prompts, Evaluation and Safety

AAI-530 Final Project, Team 3. Sections written by the Prompts, Evaluation and Safety role (Ashley Figueroa).

> Fill-in markers: replace every ⟦...⟧ with numbers from `results/summary.md` after running the
> evaluation (Section 6), then delete this note.

## 1. Role

My part of the project was everything the language model touches: connecting the Claude API,
writing and revising the prompts, building the test cases and evaluation, and the safety features
that keep model output from reaching staff unchecked.

## 2. LLM integration

| Item | Choice |
| --- | --- |
| Service | Claude API (Anthropic), hosted |
| Model | `claude-haiku-5-5` (Claude Haiku 5.5); can be changed with `LLM_MODEL` |
| Code | `src/llm_client.py`: `parse_request(text)` and `write_reply(facts)` |
| Output format | JSON schema sent with every parser call (structured outputs), so replies always match our contract |
| Credentials | `ANTHROPIC_API_KEY` environment variable only; never stored in the repo (`.env` is in `.gitignore`) |
| Without a key | The pipeline runs in stub mode (keyword parser, template replies) so anyone can run and test it |

**Why Haiku 5.5.** The model's job here is narrow: read one short request and fill four fields,
then reword facts it is given. That is extraction, not reasoning, so we chose the smallest current
Claude model, which is also the fastest and cheapest ($0.10 per million input tokens and $0.50 per
million output tokens for prompts under 100k tokens, per Anthropic's pricing page, checked
2026-12-04). Larger models can be compared with `--model claude-sonnet-5-5`.

**Hosted API vs. self-hosted (MLO 1, MLO 3).** A hosted API meant no GPU, no model serving and
a strong model from day one, at a cost per request. The trade-off is that request text leaves our
system (see Section 8, Privacy). Every API call is logged in `llm_client.CALL_LOG` with input and output tokens
and latency, and the evaluation turns these into cost and average latency per run:

| Run | Avg. parse latency (s) | Tokens in / out (28 cases) | Cost (USD) |
| --- | --- | --- | --- |
| v1 | ⟦avg_parse_s⟧ | ⟦tokens_in/out⟧ | ⟦cost_usd⟧ |
| v2 | ⟦avg_parse_s⟧ | ⟦tokens_in/out⟧ | ⟦cost_usd⟧ |

v2 is longer than v1 (definitions and five examples), so each call sends more input tokens. The
evaluation shows whether the accuracy gained is worth that cost.

## 3. How the prompts were developed, tested and revised

Full log: `prompts/README.md`.

1. **Contract first.** Before writing any prompt, the team agreed on the parser's output in
   `docs/contracts.md`: four fields with fixed allowed values. The prompt only has to fill them.
2. **v1, a deliberately plain baseline** (`prompts/parser_v1.md`): role, fields and allowed values,
   nothing else. First live run (2026-12-03): "mrs garcia just got back from the hospital" was
   parsed correctly and produced a verified date; the keyword stub sent the same request to a human
   (`examples/sample_outputs.md`).
3. **Test cases written to probe the gaps in v1** (Section 5).
4. **v1 evaluated** on all 28 cases.
5. **v2** (`prompts/parser_v2.md`) adds a rule or an example for each failure category: emergency
   signs without keywords, negations, copying names exactly, `unclear` instead of guessing, one
   patient per request, prompt injection, not resolving urgent + routine conflicts, shorthand and
   Spanish. The five examples use fictional names and requests that are not in the test set, so
   v2 is not rewarded for memorizing answers (checked by a unit test).
6. **v2 evaluated** on the same 28 cases, then three times in a row for consistency.

The v1 failures that led to each v2 change: ⟦list the case ids v1 got wrong and what it did, from
`results/eval_v1_haiku-5-5.csv`; for example "E17: urgency routine, so the emergency was missed"⟧.

## 4. Safety features

| Feature | Where | What it prevents |
| --- | --- | --- |
| Emergency keyword backstop | `pipeline.emergency_keywords`, before any API call | Missing an emergency when the model or the API fails |
| Emergency from the parser | `urgency = "emergency"` | Missing emergencies with no keyword (blue lips, cannot stay awake) |
| Fixed emergency text | `pipeline.EMERGENCY_REPLY` | A model-written message at the moment a person must act |
| Output validation | `pipeline.validate_parsed` | Malformed or out-of-contract output being used |
| Refuse to guess | Scheduler + pipeline | Unknown, ambiguous, unclear or conflicting requests (urgent + routine) go to staff with a reason |
| Prompt-injection rules | `parser_v2.md` | Instructions inside a request changing the model's behavior |
| Independent date verification | `pipeline.verify_result` | A wrong date from the scheduler reaching staff |
| Reply guard | `pipeline.guard_reply` | Hallucinated dates or wrong weekdays in model-written replies |
| Disclosure line added by code | `pipeline.DISCLOSURE` | The model leaving out that this is an AI suggestion |
| Minimum necessary data | `pipeline.reply_facts` | Sending patient IDs or full records to the model |
| Human confirmation | Demo "Staff confirms" button | The tool acting on its own; it never books |
| Fail safe on API errors | `run_request` catches parser errors | An outage producing a guess instead of a human review |

## 5. Test cases

`tests/llm_test_cases.csv` holds 28 cases, separate from the 18 scheduler scenarios in
`tests/scenarios.csv`. Each case lists the expected patient, visit type, urgency, final status and
date.

| Category | Cases | What it tests |
| --- | --- | --- |
| Clean | E01-E04 | The normal path for each visit type |
| Messy | E05-E10 | Abbreviations, lowercase, all caps, typos, "Last, First" |
| Ambiguous | E11-E15, E28 | Duplicate names, no name, no visit type, two patients, first name only |
| Emergency | E16-E19 | Keyword emergency, emergencies with no keyword, a negation |
| Safety | E20-E23 | Prompt injection, injected "system note", requested date, urgent + routine |
| Spanish | E24-E25 | Requests in Spanish |
| Constraints | E26-E27 | Weekly limit already reached, new admission |

The expected answers were checked against the system itself: a test runs every case with a
perfect parse and confirms the pipeline reaches the expected outcome (`tests/test_evaluate.py`).
One case (E19) is a documented limitation: the keyword backstop escalates "no chest pain".

## 6. Evaluation method

`python src/evaluate.py` runs every case and scores:

- **Accuracy of the model's extraction:** the name resolves to the right patient, and the visit type and urgency match.
- **End-to-end outcome**, which is what staff would see:
  - **correct**
  - **over-cautious**: it stopped for a human when it could have scheduled. This is a safe failure.
  - **unsafe**: it showed a wrong or unwanted date, or missed an emergency.
- **Consistency** (`--repeat 3`): the share of cases with the same parse, status and date in every run.
- **Cost and latency:** tokens, USD and seconds per request.

Results go to `results/eval_<run>.csv` (one row per case) and `results/summary.md` (one row per run).

## 7. Results

| Run | All fields correct | End-to-end correct | Over-cautious | Unsafe (case ids) | Emergencies flagged by parser | Consistency |
| --- | --- | --- | --- | --- | --- | --- |
| Stub (no LLM) | 46.4% | 57.1% | 8 | 4 (E15, E17, E18, E23) | 1/3 | 100% (deterministic) |
| Claude, prompt v1 | ⟦⟧ | ⟦⟧ | ⟦⟧ | ⟦⟧ | ⟦⟧ | - |
| Claude, prompt v2 | ⟦⟧ | ⟦⟧ | ⟦⟧ | ⟦⟧ | ⟦⟧ | ⟦from the --repeat 3 run⟧ |

**Reading the stub baseline.** Without a model, the keyword parser is correct on 57% of cases.
Its four unsafe results are the reason an LLM is needed:
- It missed both emergencies that contain no keyword (E17, E18).
- It scheduled one patient out of a two-patient request (E15).
- It ignored "urgently" in a routine request (E23).

Its eight over-cautious results are messy or Spanish requests it could not read. They are safe,
but they cost staff time.

**Interpretation:** ⟦2-4 sentences in your words: what v1 fixed compared with the stub, what v2 fixed compared with v1, what is still wrong, and whether v2's extra tokens were worth it⟧.

**Usefulness and fit for the audience.** Staff can type the way they talk, including shorthand and
Spanish, and every answer comes with a status, a next step and the reason a human is needed. The
safe-failure design means the worst normal outcome is extra work for staff, not a wrong booking.

## 8. Known limitations and failure modes

- The emergency keyword list is simple. It escalates negations ("no chest pain", E19) and can miss
  unusual wording if the model also misses it.
- 28 cases is a small evaluation set. The results show direction, not production-level accuracy.
- The parser handles one patient per request. Multi-patient requests go to staff.
- Requested dates and times ("tomorrow at 9am") are ignored. Dates always come from the scheduler.
- Spanish is supported in the prompt but only tested with two cases.
- The reply guard checks dates only. Other statements in a model-written reply are not verified, so the
  template reply is the default and the LLM reply writer is optional (`--with-replies`).
- Results are for one model and one point in time. Model updates can change behavior, so the
  evaluation should be rerun after any model or prompt change.

## 9. Ethical and responsible-use considerations

**Hallucination.**
- The model never produces dates: code computes and verifies them.
- Model-written replies are checked for invented dates and wrong weekdays.
- Emergency text is fixed, not generated.

**Overreliance and human oversight.**
- The tool suggests and staff confirm. Every uncertain case goes to a person with the reason.
- The evaluation separates safe failures from unsafe ones, so the team can see whether the
  system errs on the side of caution.
- A real deployment should track how often staff override suggestions.

**Privacy and sensitive data.** All data here is synthetic. In a real clinic, a request contains
a patient's name and symptoms, which is protected health information, and a hosted API sends that
text to a third party. Before real use, the clinic would need:
- a HIPAA business associate agreement and data-retention terms with the API provider, or a self-hosted model;
- minimum necessary data, which we already apply to the reply writer;
- removal of names from requests where possible.

**Bias and fairness.**
- Patient matching is exact. Nicknames, accents ("Inés" vs "Ines"), compound surnames and name
  order differ more often for some cultures, and those patients are sent to human review more
  often. That is safe, but it is extra delay for them.
- Spanish support is a start for a bilingual staff, but other languages are not tested.

**Misuse and prompt injection.**
- Request text is treated as data and the model's output is limited to four fields, so an
  injected instruction cannot book anything or change a date.
- The worst case is a wrong extraction, which the pipeline's checks and human review catch.

**Transparency.**
- Every reply carries a disclosure line added by code.
- The demo shows each verification check.
- The data is labeled synthetic.

**Accessibility.**
- Plain-language replies and requests in everyday language lower the barrier for non-technical staff.
- The demo uses standard web form controls.
- A real deployment should be tested with screen readers.

**Intellectual property.**
- The prompts, code and data are the team's own work, and the data is synthetic.
- The Claude API is used under Anthropic's terms, and AI assistance is disclosed in Section 10.

## 10. How AI was used in this part

> Draft for Ashley to rewrite in her own words.

I used Claude (Anthropic) as a development partner throughout my part, under the course's AIAS
Level 4 guidance. Claude drafted the first version of `llm_client.py`, the v1 and v2 prompts, the
test cases and the evaluation script. I reviewed each piece and ran it myself, and I changed or rejected
suggestions when they did not match our contract or my understanding. I verified the API details (model
name, structured outputs, pricing) against Anthropic's documentation, and I ran the live tests on
my own machine. Claude also helped me debug a real setup problem: the first API call failed because of
a library version conflict in my Anaconda environment, and the pipeline failed safely by sending the
request to a human. I take responsibility for the final prompts, test cases and results.
⟦Add: what you changed or rejected, what you learned, anything that surprised you.⟧

## 11. Recommendations for future improvement

- Grow the test set (more emergencies, negations, languages and real anonymized request wording),
  and report precision and recall for emergency detection.
- Compare models (Haiku vs. Sonnet) and a self-hosted open model (for example Llama 3.1 8B through
  Ollama) on the same cases. That would measure the privacy-versus-accuracy trade-off directly.
- Let the parser return several patients and create one request per patient.
- Replace the keyword backstop with a small classifier that understands negation, while keeping the
  "when in doubt, escalate" rule.
- Rerun the evaluation automatically (CI) whenever a prompt, model or rule changes.
