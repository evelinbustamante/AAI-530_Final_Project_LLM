"""Tests for src/llm_client.py with a fake API client (no key, no network, no cost).

They check what we send to the Claude API and how we handle what comes back. Real model
quality is measured separately by the evaluation run, not by these unit tests.
"""
import json
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
import llm_client as lc  # noqa: E402
import pipeline as pl  # noqa: E402
import scheduler as sch  # noqa: E402
from config import SIMULATED_TODAY as TODAY  # noqa: E402

DATA = sch.load_data(ROOT / "data")


class FakeClient:
    """Imitates anthropic.Anthropic(): records each request and returns queued answers."""

    def __init__(self, *answers, stop_reason="end_turn"):
        self.answers, self.stop_reason, self.requests = list(answers), stop_reason, []
        self.messages = self

    def create(self, **kwargs):
        self.requests.append(kwargs)
        text = self.answers.pop(0)
        return SimpleNamespace(content=[SimpleNamespace(type="text", text=text)],
                               stop_reason=self.stop_reason,
                               usage=SimpleNamespace(input_tokens=120, output_tokens=30))


@pytest.fixture(autouse=True)
def clean(monkeypatch):
    for var in ("LLM_MODEL", "PARSER_PROMPT_VERSION", "REPLY_PROMPT_VERSION", "USE_JSON_SCHEMA"):
        monkeypatch.delenv(var, raising=False)
    lc.CALL_LOG.clear()
    monkeypatch.setattr(lc, "_client", None)


def use(monkeypatch, client):
    monkeypatch.setattr(lc, "_client", client)
    return client


PARSED = {"patient_name": "Maria Garcia", "visit_type": "hospital_followup", "urgency": "urgent",
          "reason": "back from the hospital"}


def test_parse_request_sends_prompt_request_and_schema(monkeypatch):
    fake = use(monkeypatch, FakeClient(json.dumps(PARSED)))
    out = lc.parse_request("Maria Garcia is back from the hospital")
    req = fake.requests[0]
    assert json.loads(out) == PARSED
    assert req["model"] == "claude-haiku-5-5"
    assert req["system"] == lc.load_prompt("parser", "v2")   # v2 is the default
    assert "<request>\nMaria Garcia is back from the hospital\n</request>" in req["messages"][0]["content"]
    assert req["output_config"]["format"]["schema"] == lc.PARSER_SCHEMA
    assert lc.CALL_LOG[0]["input_tokens"] == 120 and lc.CALL_LOG[0]["prompt_version"] == "v2"


def test_schema_matches_the_pipeline_contract():
    props = lc.PARSER_SCHEMA["properties"]
    assert set(props["visit_type"]["enum"]) == pl.PARSED_VISIT_TYPES
    assert set(props["urgency"]["enum"]) == pl.URGENCY_LEVELS
    assert lc.PARSER_SCHEMA["additionalProperties"] is False
    assert set(lc.PARSER_SCHEMA["required"]) == set(props)


def test_settings_from_environment(monkeypatch):
    fake = use(monkeypatch, FakeClient(json.dumps(PARSED)))
    monkeypatch.setenv("LLM_MODEL", "claude-sonnet-5-5")
    monkeypatch.setenv("USE_JSON_SCHEMA", "0")
    monkeypatch.setenv("PARSER_PROMPT_VERSION", "v1")      # v1 stays available for comparison
    lc.parse_request("x")
    assert fake.requests[0]["system"] == lc.load_prompt("parser", "v1")
    assert fake.requests[0]["model"] == "claude-sonnet-5-5"
    assert "output_config" not in fake.requests[0]
    assert "Return only the JSON object." in fake.requests[0]["messages"][0]["content"]


def test_missing_prompt_version_fails_loudly(monkeypatch):
    use(monkeypatch, FakeClient("{}"))
    monkeypatch.setenv("PARSER_PROMPT_VERSION", "v9")
    with pytest.raises(FileNotFoundError):
        lc.parse_request("x")


@pytest.mark.parametrize("stop_reason", ["refusal", "max_tokens"])
def test_unusable_stop_reasons_raise(monkeypatch, stop_reason):
    use(monkeypatch, FakeClient("{", stop_reason=stop_reason))
    with pytest.raises(lc.LLMError):
        lc.parse_request("x")


def test_missing_api_key_raises(monkeypatch):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    with pytest.raises(lc.LLMError, match="ANTHROPIC_API_KEY"):
        lc.get_client()


def test_write_reply_sends_facts_only(monkeypatch):
    fake = use(monkeypatch, FakeClient("Maria Garcia can be seen Thursday, December 10, 2026."))
    facts = pl.reply_facts("suggested", sch.schedule_request("Maria Garcia", "acute", TODAY, DATA))
    lc.write_reply(facts)
    req = fake.requests[0]
    assert req["system"] == lc.load_prompt("reply_writer", "v1")
    assert "output_config" not in req
    assert json.loads(req["messages"][0]["content"].split("<facts>\n")[1].split("\n</facts>")[0]) == facts


# ---------------- through the pipeline (--mode llm) ----------------
def test_pipeline_llm_mode_end_to_end(monkeypatch):
    use(monkeypatch, FakeClient(json.dumps(PARSED),
                                "Maria Garcia can be seen Thursday, December 10, 2026 with Emily Carter, NP. "
                                "This is 9 days out; the hospital follow-up target is 7 days."))
    parser, writer = pl.load_hooks("llm")
    r = pl.run_request("Maria Garcia is back from the hospital", DATA, TODAY, parser, writer)
    assert r["status"] == "suggested" and r["date"] == "2026-12-10" and r["reply_source"] == "llm"
    assert [c["kind"] for c in lc.CALL_LOG] == ["parse", "reply"]


def test_pipeline_rejects_llm_reply_with_invented_date(monkeypatch):
    use(monkeypatch, FakeClient(json.dumps(PARSED), "Maria Garcia can be seen Monday, December 7, 2026."))
    parser, writer = pl.load_hooks("llm")
    r = pl.run_request("Maria Garcia is back from the hospital", DATA, TODAY, parser, writer)
    assert r["reply_source"] == "template_fallback" and "Thursday, December 10, 2026" in r["reply"]


def test_pipeline_emergency_never_calls_the_api(monkeypatch):
    fake = use(monkeypatch, FakeClient())
    parser, writer = pl.load_hooks("llm")
    r = pl.run_request("Maria Garcia has chest pain", DATA, TODAY, parser, writer)
    assert r["status"] == "emergency" and fake.requests == []


def test_pipeline_api_failure_goes_to_human(monkeypatch):
    use(monkeypatch, FakeClient("{", stop_reason="refusal"))
    parser, writer = pl.load_hooks("llm")
    r = pl.run_request("Maria Garcia has a cough", DATA, TODAY, parser, writer)
    assert r["status"] == "needs_human" and "LLMError" in r["escalation_reason"]


def test_v2_prompt_loads_and_examples_do_not_leak_test_cases():
    """Few-shot examples must not reuse patients or requests from the evaluation set."""
    import csv
    v2 = lc.load_prompt("parser", "v2")
    cases = list(csv.DictReader(open(ROOT / "tests" / "llm_test_cases.csv", encoding="utf-8")))
    for c in cases:
        assert c["request_text"] not in v2
    last_names = {r.last_name.lower() for r in DATA.patients.itertuples()}
    examples = [json.loads(line) for line in v2.splitlines() if line.startswith("{")]
    assert len(examples) == 5
    for ex in examples:
        assert set(ex) == set(lc.PARSER_SCHEMA["properties"])
        if ex["patient_name"]:
            assert ex["patient_name"].split()[-1].lower() not in last_names, ex["patient_name"]

