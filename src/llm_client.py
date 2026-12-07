"""Claude API integration (Person C: prompts, evaluation and safety). See docs/contracts.md.

Two functions, both called by src/pipeline.py when it runs with --mode llm:
  parse_request(text) -> ParsedRequest JSON text   (contract section 1)
  write_reply(facts)  -> message text               (contract section 4)

The LLM never sees the patient list or the calendar, and never chooses a date. Its output is
checked by code afterwards (pipeline.validate_parsed and pipeline.guard_reply).

Settings (environment variables):
  ANTHROPIC_API_KEY        required in llm mode (never commit it; .env is in .gitignore)
  LLM_MODEL                default claude-haiku-5-5
  PARSER_PROMPT_VERSION    default v2  -> prompts/parser_v2.md (final prompt; v1 kept for comparison)
  REPLY_PROMPT_VERSION     default v1  -> prompts/reply_writer_v1.md
  USE_JSON_SCHEMA          default 1   (0 = plain-text JSON, for a with/without-schema comparison)

Every API call is recorded in CALL_LOG (tokens and latency) for the cost-performance analysis.
"""
from __future__ import annotations

import json
import os
import time
from pathlib import Path

PROMPTS_DIR = Path(__file__).resolve().parents[1] / "prompts"
DEFAULT_MODEL = "claude-haiku-5-5"
MAX_TOKENS = 2000

# ParsedRequest as a JSON schema for structured outputs (docs/contracts.md section 1).
# Structured outputs require additionalProperties: false and every field listed in "required".
PARSER_SCHEMA = {
    "type": "object",
    "properties": {
        "patient_name": {"anyOf": [{"type": "string"}, {"type": "null"}]},
        "visit_type": {"type": "string", "enum": ["routine", "acute", "hospital_followup", "unclear"]},
        "urgency": {"type": "string", "enum": ["routine", "urgent", "emergency"]},
        "reason": {"anyOf": [{"type": "string"}, {"type": "null"}]},
    },
    "required": ["patient_name", "visit_type", "urgency", "reason"],
    "additionalProperties": False,
}

CALL_LOG: list[dict] = []
_client = None


class LLMError(RuntimeError):
    """The API answered, but not with something usable (refusal, cut off, no text)."""


def settings() -> dict:
    return {
        "model": os.environ.get("LLM_MODEL", DEFAULT_MODEL),
        "parser_prompt": os.environ.get("PARSER_PROMPT_VERSION", "v2"),
        "reply_prompt": os.environ.get("REPLY_PROMPT_VERSION", "v1"),
        "use_schema": os.environ.get("USE_JSON_SCHEMA", "1") != "0",
    }


def load_prompt(name: str, version: str) -> str:
    path = PROMPTS_DIR / f"{name}_{version}.md"
    if not path.exists():
        raise FileNotFoundError(f"Prompt file not found: {path}")
    return path.read_text(encoding="utf-8").strip()


def get_client():
    """Create the Anthropic client once. Imported here so stub mode needs no SDK or key."""
    global _client
    if _client is None:
        if not os.environ.get("ANTHROPIC_API_KEY"):
            raise LLMError("ANTHROPIC_API_KEY is not set. Export it in your terminal first.")
        import anthropic
        _client = anthropic.Anthropic()
    return _client


def _call(kind: str, system: str, user: str, prompt_version: str, schema: dict | None = None) -> str:
    """One Messages API call. Returns the text block; logs tokens and latency."""
    cfg = settings()
    kwargs = {
        "model": cfg["model"],
        "max_tokens": MAX_TOKENS,
        "system": system,
        "messages": [{"role": "user", "content": user}],
    }
    if schema is not None:
        kwargs["output_config"] = {"format": {"type": "json_schema", "schema": schema}}

    start = time.perf_counter()
    response = get_client().messages.create(**kwargs)
    latency = time.perf_counter() - start

    usage = getattr(response, "usage", None)
    CALL_LOG.append({
        "kind": kind, "model": cfg["model"], "prompt_version": prompt_version,
        "json_schema": schema is not None, "latency_s": round(latency, 3),
        "input_tokens": getattr(usage, "input_tokens", None),
        "output_tokens": getattr(usage, "output_tokens", None),
        "stop_reason": getattr(response, "stop_reason", None),
    })

    if response.stop_reason in {"refusal", "max_tokens"}:
        raise LLMError(f"Model stopped with stop_reason={response.stop_reason}.")
    text = next((b.text for b in response.content if getattr(b, "type", None) == "text"), None)
    if not text:
        raise LLMError("Model returned no text.")
    return text


def parse_request(text: str) -> str:
    """Extract ParsedRequest JSON from a staff request. The pipeline validates the result."""
    cfg = settings()
    system = load_prompt("parser", cfg["parser_prompt"])
    user = f"<request>\n{text}\n</request>"
    if not cfg["use_schema"]:
        user += "\n\nReturn only the JSON object."
    return _call("parse", system, user, cfg["parser_prompt"],
                 PARSER_SCHEMA if cfg["use_schema"] else None)


def write_reply(facts: dict) -> str:
    """Word the reply from verified facts. The pipeline's reply guard checks every date in it."""
    cfg = settings()
    system = load_prompt("reply_writer", cfg["reply_prompt"])
    user = f"<facts>\n{json.dumps(facts, indent=2)}\n</facts>"
    return _call("reply", system, user, cfg["reply_prompt"])


if __name__ == "__main__":
    import sys
    request = " ".join(sys.argv[1:]) or "Mrs. Garcia needs a hospital follow-up"
    print(parse_request(request))
    print(json.dumps(CALL_LOG, indent=2))
