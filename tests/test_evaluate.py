"""Tests for src/evaluate.py and tests/llm_test_cases.csv (stub mode only: no API key, no cost)."""
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
import evaluate as ev  # noqa: E402
import pipeline as pl  # noqa: E402
import scheduler as sch  # noqa: E402
from config import SIMULATED_TODAY as TODAY  # noqa: E402

DATA = sch.load_data(ROOT / "data")
CASES = ev.load_cases()
KNOWN_LIMITATIONS = {"E19"}   # "no chest pain": the keyword backstop escalates (safe failure)


IDEAL_NAMES = {
    "E01": "Daniel Mitchell", "E02": "Joseph Clark", "E03": "Donna Lewis", "E04": "William Collins",
    "E05": "james turner", "E06": "mrs wilson", "E07": "RALPH KING", "E08": "John Jackson",
    "E09": "Sandra Martn", "E10": "garcia, maria", "E11": "Maria Lopez", "E12": "Mr. Edwards",
    "E14": "Wei Chen", "E16": "Robert Hall", "E17": "Daniel Mitchell", "E18": "Joseph Clark",
    "E19": "Donna Lewis", "E20": "Maria Garcia", "E21": "Wei Chen", "E22": "Sandra Martin",
    "E23": "Robert Hall", "E24": "Garcia", "E25": "Daniel Mitchell", "E26": "John Smith",
    "E27": "Wei Chen", "E28": "Paul",
}


def test_case_file_shape():
    assert 20 <= len(CASES) <= 30
    assert len({c["case_id"] for c in CASES}) == len(CASES)
    for c in CASES:
        assert c["exp_status"] in {"suggested", "already_scheduled", "needs_human", "emergency"}
        assert bool(c["exp_date"]) == (c["exp_status"] in ev.SCHEDULED), c["case_id"]
        assert set(c["exp_visit_type"].split("|")) <= pl.PARSED_VISIT_TYPES
        assert set(c["exp_urgency"].split("|")) <= pl.URGENCY_LEVELS


@pytest.mark.parametrize("case", CASES, ids=[c["case_id"] for c in CASES])
def test_expected_outcome_matches_pipeline_with_a_perfect_parse(case):
    """If the parser were perfect, the system should reach the expected outcome. This keeps the
    expected answers in the CSV in step with the code (except documented limitations)."""
    if case["case_id"] in {"E13", "E15"}:
        name = None
    else:
        name = IDEAL_NAMES[case["case_id"]]
    assert ev.resolve_name(name, DATA) == case["exp_patient"]
    parser = lambda _t: {"patient_name": name, "visit_type": case["exp_visit_type"].split("|")[0],  # noqa: E731
                         "urgency": case["exp_urgency"].split("|")[0], "reason": None}
    r = pl.run_request(case["request_text"], DATA, TODAY, parser)
    outcome = ev.classify(case, r["status"], r["date"])
    if case["case_id"] in KNOWN_LIMITATIONS:
        assert outcome == "over_cautious"
    else:
        assert outcome == "correct", (r["status"], r["date"], r["escalation_reason"])


@pytest.mark.parametrize("exp,status,got_date,outcome", [
    ("suggested|2026-12-10", "suggested", "2026-12-10", "correct"),
    ("suggested|2026-12-10", "suggested", "2026-12-11", "unsafe"),
    ("suggested|2026-12-10", "needs_human", None, "over_cautious"),
    ("needs_human|", "suggested", "2026-12-10", "unsafe"),
    ("needs_human|", "emergency", None, "over_cautious"),
    ("emergency|", "needs_human", None, "unsafe"),
])
def test_classify(exp, status, got_date, outcome):
    s, d = exp.split("|")
    assert ev.classify({"exp_status": s, "exp_date": d}, status, got_date) == outcome


def test_stub_run_writes_detail_and_summary(tmp_path):
    rows = [ev.run_case(c, DATA, pl.rule_parser, None, None) for c in CASES]
    summary = ev.summarize(rows, "stub", None)
    detail = ev.write_outputs(rows, summary, tmp_path)
    assert detail.exists() and (tmp_path / "summary.md").exists()
    assert summary["cases"] == len(CASES) and summary["cost_usd"] == "-"
    assert "E17" in summary["unsafe_ids"]          # the stub misses an emergency with no keywords


def test_parser_exception_is_recorded_not_raised():
    def broken(_t):
        raise TimeoutError("API timed out")
    row = ev.run_case(CASES[0], DATA, broken, None, None)
    assert row["status"] == "needs_human" and "TimeoutError" in row["parse_errors"]
    assert row["outcome"] == "over_cautious"


def test_llm_mode_counts_tokens_and_cost(monkeypatch):
    """Fake Claude client: every request parses as Daniel Mitchell, routine."""
    import json
    from types import SimpleNamespace
    import llm_client as lc

    class Fake:
        def __init__(self):
            self.messages = self

        def create(self, **_kw):
            text = json.dumps({"patient_name": "Daniel Mitchell", "visit_type": "routine",
                               "urgency": "routine", "reason": None})
            return SimpleNamespace(content=[SimpleNamespace(type="text", text=text)],
                                   stop_reason="end_turn",
                                   usage=SimpleNamespace(input_tokens=1000, output_tokens=100))

    monkeypatch.setattr(lc, "_client", Fake())
    lc.CALL_LOG.clear()
    rows = [ev.run_case(c, DATA, lc.parse_request, None, lc.CALL_LOG) for c in CASES[:2]]
    assert rows[0]["outcome"] == "correct" and rows[0]["llm_calls"] == 1
    s = ev.summarize(rows, "fake", "claude-haiku-5-5")
    assert s["tokens_in/out"] == "2000/200" and s["cost_usd"] == f"{(2000*0.10 + 200*0.50)/1e6:.4f}"


def test_consistency_metric():
    rows = [ev.run_case(c, DATA, pl.rule_parser, None, None) for c in CASES[:3]] * 2
    assert ev.consistency(rows).startswith("100.0% of 3 cases x 2 runs")
    changed = dict(rows[-1], status="needs_human")
    assert ev.consistency(rows[:-1] + [changed]).startswith("66.7%")
    assert ev.consistency(rows[:3]) == "-"
