import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

import os

import gradio as gr
import pipeline
import scheduler
from config import SIMULATED_TODAY

data = scheduler.load_data(str(ROOT / "data"))

# Use Claude when an API key is set; otherwise the keyword stub, so the demo always runs.
MODE = "llm" if os.environ.get("ANTHROPIC_API_KEY") else "stub"
try:
    parser, writer = pipeline.load_hooks(MODE)
except ImportError:  # anthropic package not installed
    MODE, (parser, writer) = "stub", pipeline.load_hooks("stub")
if MODE == "llm":
    import llm_client
    _cfg = llm_client.settings()
    MODE_LABEL = f"Claude API ({_cfg['model']}, parser prompt {_cfg['parser_prompt']})"
else:
    MODE_LABEL = "stub mode (keyword parser, no API key)"


def handle(text):
    if not text.strip():
        return "Type a request first.", "", "", "", gr.update(interactive=False)
    r = pipeline.run_request(text, data, SIMULATED_TODAY, parser, writer)
    details = f"Status: {r['status']}\nNext step for staff: {r['staff_action']}\nParser: {MODE_LABEL}"
    if r.get("date"):
        details += f"\nVerified date: {r['date']}"
    if r.get("escalation_reason"):
        details += f"\nWhy a human is needed: {r['escalation_reason']}"
    checks = "\n".join(
        ("✅ " if c["passed"] else "❌ ") + c["check"]
        for c in (r.get("verification") or [])
    ) or "No checks ran (the request was stopped before scheduling)."
    can_confirm = r["status"] in ("suggested", "already_scheduled")
    return r["reply"], details, checks, "", gr.update(interactive=can_confirm)


def confirm():
    return "Confirmed by staff. (Demo only: nothing was actually booked.)"


with gr.Blocks(title="Clinic Visit Scheduling Assistant") as demo:
    gr.Markdown("# Clinic Visit Scheduling Assistant\n"
                "Type a request the way you'd say it to a coworker. "
                "This tool only **suggests** a date. Staff must confirm every booking.")
    box = gr.Textbox(label="Scheduling request",
                     placeholder="e.g. Mrs. Garcia just got back from the hospital")
    btn = gr.Button("Suggest a date", variant="primary")
    reply = gr.Textbox(label="Suggestion", lines=4)
    details = gr.Textbox(label="Status and next step", lines=3)
    checks = gr.Textbox(label="Safety checks on the date", lines=8)
    confirm_btn = gr.Button("Staff confirms", interactive=False)
    confirmed = gr.Textbox(label="Confirmation")
    gr.Examples(
        examples=["Mrs. Garcia just got back from the hospital",
                  "Mr. Garcia has chest pain",
                  "Mrs. Sardothein needs a routine visit",
                  "Mr. Smith needs a routine visit"],
        inputs=box)
    gr.Markdown(f"*All data is synthetic. No real patient information. AI-assisted suggestion. Running with: {MODE_LABEL}.*")
    outputs = [reply, details, checks, confirmed, confirm_btn]
    btn.click(handle, box, outputs)
    box.submit(handle, box, outputs)
    confirm_btn.click(confirm, None, confirmed)

if __name__ == "__main__":
    demo.launch()
