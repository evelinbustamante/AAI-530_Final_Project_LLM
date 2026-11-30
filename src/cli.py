"""Command-line demo of the scheduling logic (no LLM needed).

Examples:
  python src/cli.py --patient "Maria Garcia" --type routine
  python src/cli.py --patient "Maria Garcia" --type acute --json
  python src/cli.py --patient "Garsia" --type acute --today 2026-12-01
Visit types: routine | acute | hospital_followup
"""
import argparse
import json
import sys
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
import scheduler as sch  # noqa: E402
from config import SIMULATED_TODAY  # noqa: E402


def main():
    ap = argparse.ArgumentParser(description="Suggest a visit date for a patient.")
    ap.add_argument("--patient", required=True, help='patient name, e.g. "Maria Garcia"')
    ap.add_argument("--type", required=True, choices=["routine", "acute", "hospital_followup", "unclear"])
    ap.add_argument("--today", default=SIMULATED_TODAY.isoformat(), help="YYYY-MM-DD (default: simulated today)")
    ap.add_argument("--data-dir", default=str(Path(__file__).resolve().parents[1] / "data"))
    ap.add_argument("--json", action="store_true", help="print the full result as JSON")
    a = ap.parse_args()

    data = sch.load_data(a.data_dir)
    r = sch.schedule_request(a.patient, a.type, date.fromisoformat(a.today), data)
    if a.json:
        print(json.dumps(r, indent=2))
        return
    print(f"Status:   {r['status']}")
    if r["patient_name"]:
        print(f"Patient:  {r['patient_name']} ({r['patient_id']}) at {r['facility']}")
        print(f"Provider: {r['provider_name']}")
    if r["date"]:
        print(f"Date:     {r['date']}")
    print(f"Reason:   {r['reason']}")
    for w in r["warnings"]:
        print(f"Warning:  {w}")
    for s in r["skipped_days"]:
        print(f"Skipped:  {s['date']} - {s['reason']}")
    for c in r["candidates"]:
        print(f"Possible: {c['patient_id']} {c['first_name']} {c['last_name']} ({c['facility']})")
    print("This is a suggestion. Staff must confirm before booking.")


if __name__ == "__main__":
    main()
