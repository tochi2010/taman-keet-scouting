"""Durable Gemini Web jobs stored alongside the existing capture reports."""
import logging
import math
import secrets
import threading
from concurrent.futures import ThreadPoolExecutor
import time
from pathlib import Path

from googleapiclient.errors import HttpError

from backend.config import ROOT, settings
from integrations.drive_bridge import (
    ID, MAX_RESULT_BYTES, atomic_json, instructions, read_json, validate_result,
)
from integrations.google_exchange import GoogleExchange, local_path

MODE = "GEMINI_WEB_DRIVE"
ACTIVE = {"NOTIFYING", "NOTIFY_UNCERTAIN", "READY", "AWAITING_TASK", "WAITING", "RECEIVED"}
LABELS = {
    "QUEUED": "Pendiente de sincronización",
    "UPLOADING": "Subiendo a Google Drive",
    "UPLOADED": "MP4 confirmado en Google Drive",
    "NOTIFYING": "Enviando aviso por Gmail",
    "NOTIFY_UNCERTAIN": "Envío del aviso sin confirmar",
    "READY": "Aviso enviado · pendiente de adjuntar MP4 en Gemini",
    "AWAITING_TASK": "Gmail confirmó el aviso · inicio de la tarea por verificar",
    "WAITING": "Enviado a Gemini · esperando análisis",
    "RECEIVED": "Resultado recibido · validación pendiente",
    "INVALID": "Resultado recibido · requiere corrección",
    "VALIDATED": "JSON validado · para revisión de scouting",
    "EXPIRED": "Tiempo de espera agotado",
}
LOCK = threading.Lock()
LOGGER = logging.getLogger(__name__)
stop_event = threading.Event()
worker = None


def is_web_report(report):
    return report.get("analysis_mode") == MODE or (report.get("analysis_stage") or "").startswith("Gemini Web:")


def enqueue(path, report):
    if not settings.gemini_web or report.get("web_job") or report.get("analysis"):
        return False
    report["analysis_mode"] = MODE
    report["web_job"] = {"state": "QUEUED", "created": time.time(), "attempts": 0}
    write_state(path, report, "QUEUED")
    return True


def write_state(path, report, state):
    job = report["web_job"]
    job["state"] = state
    job.setdefault("timestamps", {})[state] = time.time()
    report.update(
        status="NEEDS_REVIEW" if state == "VALIDATED" else "WAITING_RETRY",
        analysis_stage=LABELS[state],
    )
    atomic_json(path, report)


def jobs():
    for path in (ROOT / settings.recordings_dir).glob("partido_*.json"):
        if not ID.fullmatch(path.stem):
            continue
        try:
            report = read_json(path)
        except (OSError, ValueError):
            continue
        if is_web_report(report):
            yield path, report


def clip_duration(report):
    duration = report.get("clip_duration")
    if duration is None:
        duration = report["results_seconds"] - max(0, report["start_seconds"] - 1)
    if not math.isfinite(duration) or duration <= 0:
        raise ValueError("El recorte requiere una duración positiva")
    return duration


def legacy_request(path):
    if settings.google_drive_path:
        base = local_path(settings.google_drive_path)
        request = base / "01_Pendientes" / (path.stem + ".request.json")
        if request.is_file():
            data = read_json(request)
            token = data.get("replyToken")
            if data.get("matchId") == path.stem and isinstance(token, str) and len(token) == 48:
                return token
    return secrets.token_hex(24)


def local_inbox(path):
    return path.with_suffix(".gemini-result")


def incoming(path):
    inbox = local_inbox(path)
    if inbox.is_file():
        return inbox
    if settings.google_drive_path:
        synced = local_path(settings.google_drive_path) / "03_Resultados_JSON" / (path.stem + ".json")
        if synced.is_file():
            return synced
    return None


def accept_pending(path, report):
    job = report["web_job"]
    candidate = incoming(path)
    if candidate is None:
        return
    try:
        stat = candidate.stat()
    except OSError:
        return
    version = [str(candidate), stat.st_mtime_ns, stat.st_size]
    if job.get("result_version") == version and job["state"] != "RECEIVED":
        return
    job["result_version"] = version
    write_state(path, report, "RECEIVED")
    try:
        if stat.st_size > MAX_RESULT_BYTES:
            raise ValueError("El JSON supera el máximo de 2 MB")
        raw = read_json(candidate)
        analysis = validate_result(raw, path.stem, job["token"], clip_duration(report))
    except (OSError, ValueError, OverflowError, RecursionError) as exc:
        job["error"] = str(exc) if isinstance(exc, ValueError) else "No se pudo leer el JSON"
        write_state(path, report, "INVALID")
        return
    job.pop("error", None)
    report.update(raw_analysis=raw, analysis=analysis)
    write_state(path, report, "VALIDATED")


def dispatch(path, report, exchange):
    job = report["web_job"]
    state = job["state"]
    try:
        clip = path.with_suffix(".mp4")
        clip_duration(report)
        if not clip.is_file() or not clip.stat().st_size:
            raise ValueError("No se encuentra el MP4 completo")
        job["attempts"] += 1
        job.pop("error", None)
        job.pop("retry_at", None)
        write_state(path, report, state)
        transport = exchange()
        if state != "UPLOADED":
            if not job.get("token"):
                job["token"] = legacy_request(path)
            if not job.get("drive_id"):
                job["drive_id"] = transport.new_id()
            state = "UPLOADING"
            write_state(path, report, state)
            job["drive_url"] = transport.upload(clip, job["drive_id"])
            state = "UPLOADED"
            write_state(path, report, state)
    except Exception as exc:
        job["error"] = str(exc) if isinstance(exc, ValueError) else "Drive/OAuth: " + transport_error(exc)
        job["retry_at"] = time.time() + min(300, 10 * 2 ** min(job["attempts"], 5))
        write_state(path, report, state)
        return
    write_state(path, report, "NOTIFYING")
    try:
        task_prompt = None
        if settings.gemini_gmail_monitor_enabled:
            task_prompt = instructions(path.stem, job["token"], clip_duration(report))
        job["gmail_id"] = transport.notify(path.stem, job["drive_url"], task_prompt)
    except Exception as exc:
        job["error"] = "Gmail: " + transport_error(exc)
        if isinstance(exc, HttpError) and exc.resp.status in (401, 403, 429):
            job["retry_at"] = time.time() + min(300, 10 * 2 ** min(job["attempts"], 5))
            write_state(path, report, "UPLOADED")
        else:
            write_state(path, report, "NOTIFY_UNCERTAIN")
        return
    if settings.gemini_gmail_monitor_enabled:
        job["deadline"] = time.time() + settings.gemini_result_timeout_seconds
        write_state(path, report, "AWAITING_TASK")
    else:
        write_state(path, report, "READY")


def transport_error(exc):
    if isinstance(exc, HttpError):
        return f"HTTP {exc.resp.status}"
    return type(exc).__name__


def tick(exchange=GoogleExchange, submit=None, dispatching=None):
    if not settings.gemini_web:
        return
    with LOCK:
        pending = []
        occupied = 0
        for path, report in jobs():
            if not report.get("web_job"):
                enqueue(path, report)
            job = report.get("web_job")
            if not job:
                continue
            state = job["state"]
            if state == "NOTIFYING" and path != dispatching:
                job["error"] = "El proceso se cerró antes de confirmar el aviso"
                write_state(path, report, "NOTIFY_UNCERTAIN")
            if job["state"] in {"READY", "AWAITING_TASK", "WAITING", "NOTIFY_UNCERTAIN", "RECEIVED", "INVALID", "EXPIRED"}:
                accept_pending(path, report)
            if job["state"] in {"AWAITING_TASK", "WAITING"} and time.time() >= job["deadline"]:
                job["error"] = "Gemini no devolvió un JSON dentro del tiempo configurado"
                write_state(path, report, "EXPIRED")
            if job["state"] in ACTIVE:
                occupied += 1
            if job["state"] in {"QUEUED", "UPLOADING", "UPLOADED"} and time.time() >= job.get("retry_at", 0):
                pending.append((path, report))
    for path, report in sorted(pending, key=lambda item: item[1]["web_job"]["created"]):
        if occupied >= settings.gemini_max_inflight:
            break
        if submit:
            submit(path, report, exchange)
            break
        dispatch(path, report, exchange)
        occupied += report["web_job"]["state"] in ACTIVE


def start_worker():
    global worker
    if worker and worker.is_alive():
        return
    stop_event.clear()

    def run():
        future = None
        active_path = None
        with ThreadPoolExecutor(max_workers=1, thread_name_prefix="google-exchange") as uploads:
            def submit(path, report, exchange):
                nonlocal future, active_path
                if future is None or future.done():
                    if future is not None:
                        try:
                            future.result()
                        except Exception:
                            LOGGER.exception("Error guardando un trabajo de Google")
                    active_path = path
                    future = uploads.submit(dispatch, path, report, exchange)

            while not stop_event.is_set():
                try:
                    tick(submit=submit, dispatching=active_path if future and not future.done() else None)
                except Exception:
                    LOGGER.exception("Error local en la cola de Gemini Web")
                stop_event.wait(settings.gemini_result_poll_seconds)

    worker = threading.Thread(target=run, name="gemini-web-queue", daemon=True)
    worker.start()


def stop_worker():
    stop_event.set()


def snapshot(report):
    job = report.get("web_job")
    if not job:
        return None
    return {key: job.get(key) for key in (
        "state", "drive_url", "created", "attempts", "retry_at", "deadline", "error", "timestamps",
    )}


def prompt(path, report):
    job = report.get("web_job") or {}
    if not job.get("drive_url"):
        raise ValueError("El MP4 aún no está disponible en Drive")
    return instructions(path.stem, job["token"], clip_duration(report))


def mark_submitted(path):
    with LOCK:
        report = read_json(path)
        job = report.get("web_job") or {}
        if job.get("state") not in {"READY", "AWAITING_TASK", "NOTIFY_UNCERTAIN", "EXPIRED", "INVALID"}:
            raise ValueError("El partido no está disponible para marcar un envío")
        if job["state"] not in ACTIVE:
            occupied = sum((other.get("web_job") or {}).get("state") in ACTIVE for _, other in jobs())
            if occupied >= settings.gemini_max_inflight:
                raise ValueError("La cola alcanzó el límite de trabajos activos")
        job["deadline"] = time.time() + settings.gemini_result_timeout_seconds
        job.pop("error", None)
        job.pop("retry_at", None)
        write_state(path, report, "WAITING")


def retry_notice(path):
    with LOCK:
        report = read_json(path)
        job = report.get("web_job") or {}
        if job.get("state") != "NOTIFY_UNCERTAIN":
            raise ValueError("El partido no tiene un aviso sin confirmar")
        job.pop("retry_at", None)
        write_state(path, report, "UPLOADED")


def store_result(path, raw):
    with LOCK:
        report = read_json(path)
        job = report.get("web_job") or {}
        if job.get("state") not in {"READY", "AWAITING_TASK", "WAITING", "NOTIFY_UNCERTAIN", "RECEIVED", "INVALID", "EXPIRED"}:
            raise ValueError("El partido no admite resultados en su estado actual")
        if not isinstance(raw, dict) or raw.get("matchId") != path.stem or raw.get("replyToken") != job["token"]:
            raise ValueError("El JSON no corresponde a este partido y solicitud")
        atomic_json(local_inbox(path), raw)
        write_state(path, report, "RECEIVED")
