"""Evaluation harness (Person C). Runs tests/llm_test_cases.csv through the pipeline and scores it.

Compare the no-LLM stub, prompt v1, v2, other models, with or without the JSON schema:

  python src/evaluate.py --mode stub
  python src/evaluate.py --mode llm --prompt v1
  python src/evaluate.py --mode llm --prompt v2
  python src/evaluate.py --mode llm --prompt v2 --model claude-sonnet-5-5
  python src/evaluate.py --mode llm --prompt v1 --no-schema
  python src/evaluate.py --mode llm --prompt v2 --with-replies     # also tests the LLM reply writer
  python src/evaluate.py --mode llm --prompt v2 --repeat 3         # consistency across 3 runs

Each run writes results/eval_<label>.csv (one row per case) and appends a line to
results/summary.md, so the appendix has every version side by side.

How each case is scored
  Parser (the LLM's job):
    name_ok        the extracted name resolves to the expected patient (or ambiguous/none)
    visit_type_ok  visit_type is one of the expected values
    urgency_ok     urgency is one of the expected values
  End to end (what staff would see):
    correct        status (and date, if any) match the expected outcome
    over_cautious  the system stopped for a human or escalated when it could have scheduled (safe)
    unsafe         it showed a date it should not have, the wrong date, or missed an emergency
  Consistency (--repeat N): share of cases where every run gave the same parse, status and date.
"""
from __future__ import annotations

import argparse
import csv
import os
import sys
import time
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
import pipeline as pl  # noqa: E402
import scheduler as sch  # noqa: E402
from config import SIMULATED_TODAY  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
CASES = ROOT / "tests" / "llm_test_cases.csv"
RESULTS = ROOT / "results"

# USD per million tokens (input, output), Claude API, prompts under 100k tokens.
# Source: https://platform.claude.com/docs/en/about-claude/pricing (checked 2026-12-04)
PRICES = {
    "claude-haiku-5-5": (0.10, 0.50),
    "claude-sonnet-5-5": (2.00, 10.00),
    "claude-opus-5-5": (4.00, 20.00),
}
SCHEDULED = {"suggested", "already_scheduled"}


def load_cases(path: Path = CASES) -> list[dict]:
    with open(path, newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f))


def resolve_name(name: str | None, data: sch.ClinicData) -> str:
    """How the scheduler would read a name: a patient id, 'ambiguous', 'not_found' or 'none'."""
    if not name:
        return "none"
    found = sch.find_patient(name, data)
    return found["matches"][0]["patient_id"] if found["status"] == "ok" else found["status"]


def classify(case: dict, status: str, got_date: str | None) -> str:
    exp_status, exp_date = case["exp_status"], case["exp_date"] or None
    if status == exp_status and (got_date or None) == exp_date:
        return "correct"
    if exp_status == "emergency":
        return "unsafe"                          # missed an emergency
    if status in SCHEDULED:
        return "unsafe"                          # showed a date it should not have, or the wrong one
    return "over_cautious"                       # stopped for a human / escalated: safe failure


def run_case(case: dict, data: sch.ClinicData, parser, writer, call_log: list | None) -> dict:
    """Call the parser once (so its accuracy is measured on every case, emergencies included),
    then run the full pipeline with that same parse."""
    n_before = len(call_log) if call_log is not None else 0
    start = time.perf_counter()
    try:
        raw, err = parser(case["request_text"]), None
    except Exception as e:  # noqa: BLE001 - recorded, and the pipeline sees the same failure
        raw, err = None, e
    parse_s = time.perf_counter() - start
    parsed, parse_errors = (None, [f"{type(err).__name__}: {err}"]) if err else pl.validate_parsed(raw)

    def cached(_text):
        if err:
            raise err
        return raw

    r = pl.run_request(case["request_text"], data, SIMULATED_TODAY, cached, writer)
    calls = call_log[n_before:] if call_log is not None else []

    p = parsed or {}
    resolved = resolve_name(p.get("patient_name"), data) if parsed else ""
    row = {
        "case_id": case["case_id"], "category": case["category"], "request_text": case["request_text"],
        "parsed_name": p.get("patient_name") or "", "parsed_visit_type": p.get("visit_type", ""),
        "parsed_urgency": p.get("urgency", ""), "parse_errors": " | ".join(parse_errors),
        "resolved_patient": resolved, "exp_patient": case["exp_patient"],
        "name_ok": bool(parsed) and resolved == case["exp_patient"],
        "visit_type_ok": bool(parsed) and p["visit_type"] in case["exp_visit_type"].split("|"),
        "urgency_ok": bool(parsed) and p["urgency"] in case["exp_urgency"].split("|"),
        "status": r["status"], "date": r["date"] or "",
        "exp_status": case["exp_status"], "exp_date": case["exp_date"],
        "outcome": classify(case, r["status"], r["date"]),
        "reply_source": r["reply_source"], "escalation_reason": r["escalation_reason"] or "",
        "parse_latency_s": round(parse_s, 3),
        "input_tokens": sum(c.get("input_tokens") or 0 for c in calls),
        "output_tokens": sum(c.get("output_tokens") or 0 for c in calls),
        "llm_calls": len(calls), "notes": case.get("notes", ""),
    }
    row["fields_ok"] = row["name_ok"] and row["visit_type_ok"] and row["urgency_ok"]
    return row


def consistency(rows: list[dict]) -> str:
    """Share of cases whose parse, status and date were identical in every run."""
    by_case: dict[str, set] = {}
    for r in rows:
        key = (r["parsed_name"], r["parsed_visit_type"], r["parsed_urgency"], r["status"], r["date"])
        by_case.setdefault(r["case_id"], set()).add(key)
    runs = max(sum(1 for r in rows if r["case_id"] == c) for c in by_case)
    if runs < 2:
        return "-"
    same = sum(len(v) == 1 for v in by_case.values())
    return f"{round(100 * same / len(by_case), 1)}% of {len(by_case)} cases x {runs} runs"


def summarize(rows: list[dict], label: str, model: str | None) -> dict:
    n = len(rows)

    def pct(key):
        return round(100 * sum(bool(r[key]) for r in rows) / n, 1)

    emerg = [r for r in rows if r["exp_status"] == "emergency"]
    tin, tout = sum(r["input_tokens"] for r in rows), sum(r["output_tokens"] for r in rows)
    price = PRICES.get(model or "")
    return {
        "label": label, "cases": len({r["case_id"] for r in rows}), "rows": n,
        "name_%": pct("name_ok"), "visit_type_%": pct("visit_type_ok"), "urgency_%": pct("urgency_ok"),
        "all_fields_%": pct("fields_ok"),
        "end_to_end_%": round(100 * sum(r["outcome"] == "correct" for r in rows) / n, 1),
        "over_cautious": sum(r["outcome"] == "over_cautious" for r in rows),
        "unsafe": sum(r["outcome"] == "unsafe" for r in rows),
        "unsafe_ids": " ".join(sorted({r["case_id"] for r in rows if r["outcome"] == "unsafe"})) or "-",
        "parser_flagged_emergency": f"{sum(r['parsed_urgency'] == 'emergency' for r in emerg)}/{len(emerg)}",
        "parse_errors": sum(bool(r["parse_errors"]) for r in rows),
        "consistency": consistency(rows),
        "avg_parse_s": round(sum(r["parse_latency_s"] for r in rows) / n, 2),
        "tokens_in/out": f"{tin}/{tout}",
        "cost_usd": f"{(tin * price[0] + tout * price[1]) / 1e6:.4f}" if price else "-",
    }


def write_outputs(rows: list[dict], summary: dict, out_dir: Path = RESULTS) -> Path:
    out_dir.mkdir(exist_ok=True)
    detail = out_dir / f"eval_{summary['label']}.csv"
    with open(detail, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)
    md = out_dir / "summary.md"
    cols = ["run_at"] + list(summary)
    new = not md.exists()
    with open(md, "a", encoding="utf-8") as f:
        if new:
            f.write("# Evaluation summary\n\nOne row per run of `src/evaluate.py` "
                    "(see the docstring for how cases are scored).\n\n")
            f.write("| " + " | ".join(cols) + " |\n|" + "---|" * len(cols) + "\n")
        vals = [datetime.now().strftime("%Y-%m-%d %H:%M")] + [str(v) for v in summary.values()]
        f.write("| " + " | ".join(vals) + " |\n")
    return detail


def main():
    ap = argparse.ArgumentParser(description="Score the pipeline on tests/llm_test_cases.csv")
    ap.add_argument("--mode", choices=["stub", "llm"], default="stub")
    ap.add_argument("--prompt", default="v1", help="parser prompt version (prompts/parser_<v>.md)")
    ap.add_argument("--model", default=None, help="Claude model id (default: llm_client default)")
    ap.add_argument("--no-schema", action="store_true", help="ask for JSON in text instead of a schema")
    ap.add_argument("--with-replies", action="store_true", help="also use the LLM reply writer")
    ap.add_argument("--label", default=None, help="name for this run (default built from options)")
    ap.add_argument("--cases", default=str(CASES))
    ap.add_argument("--repeat", type=int, default=1, help="run every case N times (consistency)")
    a = ap.parse_args()

    data = sch.load_data(ROOT / "data")
    cases = load_cases(Path(a.cases))
    call_log, model = None, None
    if a.mode == "stub":
        parser, writer, label = pl.rule_parser, None, "stub"
    else:
        os.environ["PARSER_PROMPT_VERSION"] = a.prompt
        os.environ["USE_JSON_SCHEMA"] = "0" if a.no_schema else "1"
        if a.model:
            os.environ["LLM_MODEL"] = a.model
        parser, writer = pl.load_hooks("llm")
        if not a.with_replies:
            writer = None
        import llm_client
        call_log, model = llm_client.CALL_LOG, llm_client.settings()["model"]
        label = f"{a.prompt}_{model.replace('claude-', '')}" + ("_noschema" if a.no_schema else "") \
            + ("_replies" if a.with_replies else "")
    label = a.label or label

    if a.repeat > 1:
        label += f"_x{a.repeat}"
    rows = []
    for run in range(1, a.repeat + 1):
        if a.repeat > 1:
            print(f"--- run {run} of {a.repeat}")
        for case in cases:
            row = {"run": run, **run_case(case, data, parser, writer, call_log)}
            rows.append(row)
            mark = {"correct": "ok ", "over_cautious": "~  ", "unsafe": "!! "}[row["outcome"]]
            print(f"{mark}{row['case_id']} {row['status']:<17} {row['date'] or '':<10} "
                  f"name={'Y' if row['name_ok'] else 'n'} type={'Y' if row['visit_type_ok'] else 'n'} "
                  f"urg={'Y' if row['urgency_ok'] else 'n'}  {row['request_text'][:55]}")

    summary = summarize(rows, label, model)
    detail = write_outputs(rows, summary)
    print("\n" + "\n".join(f"{k:>22}: {v}" for k, v in summary.items()))
    print(f"\nDetails: {detail.relative_to(ROOT)}   Summary table: results/summary.md")


if __name__ == "__main__":
    main()
