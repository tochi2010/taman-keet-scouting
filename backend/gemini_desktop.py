"""Local-only lifecycle controls for the experimental Gemini browser worker."""
import os
import subprocess
import sys
import threading
from pathlib import Path

from fastapi import APIRouter, HTTPException, Request
from backend.config import ROOT, settings
from integrations.drive_bridge import read_json

router = APIRouter(prefix="/api/gemini-desktop")
HOME = Path(os.environ.get("LOCALAPPDATA", Path.home())) / "TamanKeetScouting"
STATUS = HOME / "gemini-bridge-status.json"
STOP = HOME / "gemini-bridge-stop"
EXE = ROOT / "TamanKeet-Gemini-Bridge.exe"
LOCK = threading.Lock()
process = None


def allowed(request):
    origin = request.headers.get("origin")
    if request.headers.get("X-Scouting-Action") != "gemini-desktop" or origin not in (
        None, "http://127.0.0.1:5173", "http://localhost:5173",
        "http://127.0.0.1:8000", "http://localhost:8000",
    ):
        raise HTTPException(403, "Control disponible solo desde Scouting local")
    if not settings.gemini_web_local:
        raise HTTPException(409, "Selecciona GEMINI_WEB_LOCAL")


def snapshot():
    running = process is not None and process.poll() is None
    state = {"state": "STOPPED", "message": "Puente detenido", "matchId": None}
    if running:
        state.update(state="STARTING", message="Abriendo navegador")
        try:
            current = read_json(STATUS)
            if isinstance(current, dict):
                state.update({key: current.get(key) for key in ("state", "message", "matchId")})
        except (OSError, ValueError):
            pass
    elif process is not None and process.returncode:
        state.update(state="ERROR", message="El puente se cerró con un error. Revisa el acceso a Gemini y vuelve a iniciar.")
        try:
            current = read_json(STATUS)
            if current.get("state") == "ERROR":
                state["message"] = current.get("message", state["message"])
        except (OSError, ValueError, AttributeError):
            pass
    return {**state, "running": running, "available": EXE.is_file(),
            "stopRequested": running and STOP.exists()}


@router.get("/status")
def status(request: Request):
    allowed(request)
    with LOCK:
        return snapshot()


@router.post("/start")
def start(request: Request):
    allowed(request)
    global process
    with LOCK:
        if process is not None and process.poll() is None:
            return snapshot()
        if not EXE.is_file():
            raise HTTPException(503, "Falta TamanKeet-Gemini-Bridge.exe junto al lanzador. Usa el paquete de prueba completo.")
        HOME.mkdir(parents=True, exist_ok=True)
        STOP.unlink(missing_ok=True)
        STATUS.unlink(missing_ok=True)
        env = dict(os.environ, TAMAN_KEET_MANAGED_BRIDGE="1")
        log = HOME / "gemini-bridge.log"
        try:
            with log.open("ab") as output:
                process = subprocess.Popen(
                    [str(EXE)], cwd=str(ROOT), env=env, stdin=subprocess.DEVNULL,
                    stdout=output, stderr=subprocess.STDOUT,
                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                )
        except OSError as exc:
            raise HTTPException(503, "No se pudo iniciar el puente de Windows") from exc
        return snapshot()


@router.post("/stop")
def stop(request: Request):
    allowed(request)
    with LOCK:
        if process is not None and process.poll() is None:
            HOME.mkdir(parents=True, exist_ok=True)
            STOP.touch()
        return snapshot()
