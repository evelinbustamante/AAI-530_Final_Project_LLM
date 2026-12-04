import sys
sys.path.insert(0, "src")

import gradio as gr
import pipeline
import scheduler
from config import SIMULATED_TODAY

data = scheduler.load_data("data")


def handle(text):
    if not text.strip():
        return "Type a request first.", "", ""
    r = pipeline.run_request(text, data, SIMULATED_TODAY)
    details = f"Status: {r['status']}\nNext step for staff: {r['staff_action']}"
    if r.get("date"):
        details += f"\nVerified date: {r['date']}"
    if r.get("escalation_reason"):
        details += f"\nWhy a human is needed: {r['escalation_reason']}"
    checks = "\n".join(
        ("✅ " if c["passed"] else "❌ ") + c["check"]
        for c in (r.get("verification") or [])
    ) or "No checks ran (the request was stopped before scheduling)."
    return r["reply"], details, checks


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
    confirm_btn = gr.Button("Staff confirms")
    confirmed = gr.Textbox(label="Confirmation")
    gr.Examples(
        examples=["Mrs. Garcia just got back from the hospital",
                  "Mr. Garcia has chest pain",
                  "Mr. Smith needs a routine visit"],
        inputs=box)
    gr.Markdown("*All data is synthetic. No real patient information. AI-assisted suggestion.*")
    btn.click(handle, box, [reply, details, checks])
    box.submit(handle, box, [reply, details, checks])
    confirm_btn.click(confirm, None, confirmed)

if __name__ == "__main__":
    demo.launch()
