"""Hermes bridge for Gemini Web local analysis.

This module provides the bridge between the local queue and Gemini Web.
It supports both manual and (future) automated workflows.

CURRENT STATE (2026-11-25):
- Local queue system: WORKING (all 14 tests pass)
- API endpoints: WORKING (integrated in backend)
- Frontend panel: WORKING (integrated in frontend)
- JSON validation: WORKING (uses real schema from drive_bridge.py)
- Browser automation: PARTIAL - Gemini Web UI can be opened, but
  automated file upload and response extraction is NOT YET RELIABLE.
  The browser_exec tool can navigate and execute JS, but CDP interaction
  with the Gemini Web UI (file upload dropdown, response extraction)
  has not been fully implemented due to dynamic UI and authentication requirements.

MANUAL WORKFLOW (currently supported):
1. User adds MP4 via frontend panel → enters READY state
2. User clicks "Copiar instrucciones" → prompt + schema copied to clipboard
3. User clicks "Abrir Gemini Web" → opens https://gemini.google.com/app
4. User manually: attaches MP4, pastes prompt, sends
5. User copies JSON response → clicks "Pegar resultado" → pastes JSON
6. System validates → VALIDATED state → appears in dashboard

AUTOMATED WORKFLOW (future):
- Requires reliable browser automation for:
  - File upload via "Cargas y herramientas" dropdown
  - Waiting for Gemini response
  - Extracting JSON from response
  - Handling authentication/login state
"""
import logging
import threading
import time
from pathlib import Path
from typing import Optional

from backend.config import ROOT, settings
from integrations import web_queue_local

LOGGER = logging.getLogger(__name__)

stop_event = threading.Event()
worker_thread: Optional[threading.Thread] = None
GEMINI_WEB_URL = "https://gemini.google.com/app"


def start_bridge():
    """Start the Hermes bridge worker."""
    global worker_thread
    if worker_thread and worker_thread.is_alive():
        return {"status": "already_running"}

    if not settings.gemini_web_local:
        return {"status": "disabled", "error": "GEMINI_WEB_LOCAL mode not enabled"}

    stop_event.clear()

    def run():
        LOGGER.info("Hermes bridge started (manual mode)")
        while not stop_event.is_set():
            try:
                process_ready_jobs()
            except Exception:
                LOGGER.exception("Error in Hermes bridge")
            stop_event.wait(settings.gemini_result_poll_seconds)
        LOGGER.info("Hermes bridge stopped")

    worker_thread = threading.Thread(target=run, name="hermes-gemini-bridge", daemon=True)
    worker_thread.start()
    return {"status": "started", "mode": "manual"}


def stop_bridge():
    """Stop the Hermes bridge worker."""
    global worker_thread
    stop_event.set()
    if worker_thread:
        worker_thread.join(timeout=5)
        worker_thread = None
    return {"status": "stopped"}


def process_ready_jobs():
    """Find and process READY jobs from the local queue.

    In manual mode, this just monitors for jobs that need attention.
    The actual Gemini Web interaction is done by the user via the frontend.
    """
    for path, report in web_queue_local.jobs():
        job = report.get("web_job") or {}
        state = job.get("state")

        # Check for expired jobs
        if state in {"AWAITING_USER", "WAITING"} and time.time() >= job.get("deadline", float("inf")):
            job["error"] = "Gemini no devolvió un JSON dentro del tiempo configurado"
            web_queue_local.write_state(path, report, "EXPIRED")
            LOGGER.warning(f"Job {path.stem} expired")

        # Accept pending results (from manual paste or future automation)
        if state in {"READY", "AWAITING_USER", "WAITING", "RECEIVED", "INVALID", "EXPIRED"}:
            web_queue_local.accept_pending(path, report)


def get_bridge_status():
    """Get the current status of the Hermes bridge."""
    return {
        "running": worker_thread is not None and worker_thread.is_alive(),
        "mode": settings.analysis_mode,
        "gemini_web_local": settings.gemini_web_local,
        "automation": "manual",  # "automated" when browser automation is ready
    }


# --- Automation stubs (not yet implemented) ---

def automate_gemini_web(mp4_path: str, prompt_text: str, match_id: str) -> Optional[dict]:
    """
    Automate Gemini Web to analyze an MP4.

    NOT YET IMPLEMENTED - returns None to indicate manual intervention needed.

    Required steps for full automation:
    1. Open Gemini Web (https://gemini.google.com/app)
    2. Ensure user is logged in (Google account with AI Pro)
    3. Click "Cargas y herramientas" → "Subir archivos"
    4. Select and upload the MP4 file
    5. Wait for file processing
    5. Find the chat input (role="textbox", aria-label="Ingresa una instrucción para Gemini")
    6. Paste the prompt and send (Enter)
    7. Wait for response (poll for completion)
    8. Extract JSON from response (last message, code block or raw JSON)
    9. Parse and return

    Current blockers:
    - Gemini Web requires authentication (Google account)
    - File upload UI is dynamic (dropdown menu)
    - Response format varies (may be in code block or plain text)
    - No official API for this workflow
    - Anti-bot measures may block automated interaction

    Returns:
        Parsed JSON dict or None if not implemented/blocked
    """
    LOGGER.warning(f"Automation not implemented for {match_id} - manual workflow required")
    return None


def check_automation_feasibility() -> dict:
    """Check if automated Gemini Web interaction is feasible."""
    return {
        "feasible": False,
        "reason": "Browser automation for Gemini Web file upload and response extraction not yet implemented. "
                  "Requires: authenticated session handling, dynamic UI interaction, "
                  "response parsing, anti-bot compliance.",
        "manual_workflow": "Use frontend panel: Copiar instrucciones → Abrir Gemini Web → "
                           "Adjuntar MP4 → Pegar prompt → Enviar → Copiar respuesta → Pegar resultado",
        "tested_with": "browser_exec tool can navigate and execute JS, but CDP interaction "
                       "with file upload dropdown and response extraction needs more work.",
    }
