"""Durable local Gemini Web jobs for MP4 files without Drive/Gmail."""
import json
import logging
import math
import re
import secrets
import threading
import time
from pathlib import Path
from tempfile import TemporaryDirectory

from backend.config import ROOT, settings
from capture import youtube
from integrations.drive_bridge import ID, MAX_RESULT_BYTES, atomic_json, read_json, validate_result

MODE = "GEMINI_WEB_LOCAL"
MAX_VIDEO_BYTES = 2_000_000_000
ACTIVE = {"READY", "AGENT_WORKING", "AWAITING_USER", "WAITING", "RECEIVED", "INVALID", "EXPIRED"}
LABELS = {
    "DOWNLOAD_PENDING": "YouTube · descarga pendiente",
    "DOWNLOADING": "YouTube · guardando MP4 en esta computadora",
    "DOWNLOAD_FAILED": "YouTube · no se pudo guardar el MP4",
    "QUEUED": "Pendiente de procesar",
    "READY": "MP4 listo · abre Gemini Web y adjunta el video",
    "AGENT_WORKING": "Hermes está adjuntando el MP4 y esperando a Gemini Web",
    "AWAITING_USER": "Instrucciones copiadas · esperando que adjuntes el MP4 en Gemini Web",
    "WAITING": "Enviado a Gemini · esperando análisis",
    "RECEIVED": "Resultado recibido · validación pendiente",
    "INVALID": "Resultado recibido · requiere corrección",
    "SAVING_DATABASE": "Guardando resultado validado en SQLite",
    "VALIDATED": "JSON validado · para revisión de scouting",
    "EXPIRED": "Tiempo de espera agotado",
}
LOCK = threading.RLock()
LOGGER = logging.getLogger(__name__)
stop_event = threading.Event()
worker = None
download_worker = None


def is_web_report(report):
    return report.get("analysis_mode") == MODE or (report.get("analysis_stage") or "").startswith("Gemini Web Local:")


def enqueue(path, report):
    if not settings.gemini_web_local or report.get("web_job") or report.get("analysis"):
        return False
    report["analysis_mode"] = MODE
    report["web_job"] = {"state": "QUEUED", "created": time.time(), "attempts": 0}
    write_state(path, report, "QUEUED")
    return True


def enqueue_youtube(path, url, start, end):
    report = {
        "analysis_mode": MODE,
        "source": url,
        "youtube_range": [start, end],
        "web_job": {"created": time.time(), "attempts": 0, "download_attempts": 0},
    }
    with LOCK:
        write_state(path, report, "DOWNLOAD_PENDING")


def download_youtube(path, report):
    try:
        with TemporaryDirectory(prefix="youtube-", dir=path.parent) as folder:
            start, end = report["youtube_range"]
            downloaded, duration = youtube.download(report["source"], Path(folder), start, end, MAX_VIDEO_BYTES)
            clip = path.with_suffix(".mp4")
            downloaded.replace(clip)
        report.update(clip=str(clip), clip_duration=duration)
        with LOCK:
            write_state(path, report, "QUEUED")
    except Exception as exc:
        LOGGER.warning("Descarga de YouTube fallida para %s: %s", path.stem, exc)
        report["web_job"]["error"] = str(exc) if isinstance(exc, ValueError) else "No se pudo guardar el MP4 en el disco"
        with LOCK:
            write_state(path, report, "DOWNLOAD_FAILED")


def write_state(path, report, state):
    job = report["web_job"]
    job["state"] = state
    job.setdefault("timestamps", {})[state] = time.time()
    report.update(
        status="NEEDS_REVIEW" if state == "VALIDATED" else "WAITING_RETRY",
        analysis_stage=f"Gemini Web Local: {LABELS[state]}",
    )
    atomic_json(path, report)
    try:
        from backend.scouting_store import sync_analysis_job
        sync_analysis_job(path, report)
    except Exception:
        LOGGER.exception("No se pudo reflejar el trabajo en SQLite; se conserva la cola en disco")


def jobs():
    recordings_dir = Path(settings.recordings_dir)
    if not recordings_dir.is_absolute():
        recordings_dir = ROOT / recordings_dir
    for path in recordings_dir.glob("partido_*.json"):
        if not ID.fullmatch(path.stem):
            continue
        try:
            report = read_json(path)
        except (OSError, ValueError):
            continue
        if not isinstance(report,dict) or (report.get('web_job') is not None and not isinstance(report['web_job'],dict)):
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


def local_inbox(path):
    return path.with_suffix(".gemini-result")


def incoming(path):
    inbox = local_inbox(path)
    if inbox.is_file():
        return inbox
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
    from integrations.scouting_quality import quality_report
    report["quality_review"] = quality_report(raw, clip_duration(report))
    report.update(raw_analysis=raw, analysis=analysis)
    write_state(path, report, "SAVING_DATABASE")
    save_database(path, report)


def save_database(path, report):
    from backend.scouting_store import persist
    try:
        if "official_review" not in report:
            from integrations.official_compare import compare
            report["official_review"] = compare(report)
        persist(path, report)
    except Exception as exc:
        LOGGER.exception("No se pudo guardar %s en SQLite", path.stem)
        previous = report.get("database", {})
        attempts = previous.get("attempts", 0) + 1
        report["database"] = {"stored": False, "attempts": attempts,
            "error": type(exc).__name__, "retry_at": time.time() + min(300, 5 * 2 ** min(attempts, 6))}
        atomic_json(path, report)
        return
    report["database"] = {"stored": True, "saved_at": time.time()}
    write_state(path, report, "VALIDATED")


def generate_token():
    return secrets.token_hex(24)


def tick():
    global download_worker
    if not settings.gemini_web_local:
        return
    with LOCK:
        pending = []
        downloads = []
        occupied = 0
        for path, report in jobs():
            if not report.get("web_job"):
                enqueue(path, report)
            job = report.get("web_job")
            if not job:
                continue
            state = job["state"]
            if state == "SAVING_DATABASE":
                if time.time() >= report.get("database", {}).get("retry_at", 0):
                    save_database(path, report)
                continue
            if state in {"DOWNLOAD_PENDING", "DOWNLOADING"}:
                downloads.append((path, report))
                continue
            if state == "AGENT_WORKING":
                if time.time() >= job.get("agent_lease_until", float("inf")):
                    job.pop("agent_claim_id", None)
                    job.pop("agent_lease_until", None)
                    job["error"] = "Hermes perdió el lease del trabajo; vuelve a intentarlo"
                    cp=job.get('agent_checkpoint') or {}
                    if cp.get('sendIntent') and not cp.get('conversationUrl'):
                        job['error']='Se interrumpió un envío sin conversación recuperable; se evita reenviarlo a ciegas'
                        write_state(path,report,'AWAITING_USER')
                    else:write_state(path, report, "READY")
                else:
                    occupied += 1
                continue
            if job["state"] in {"READY", "AWAITING_USER", "WAITING", "NOTIFY_UNCERTAIN", "RECEIVED", "INVALID", "EXPIRED"}:
                accept_pending(path, report)
            if job["state"] in {"AWAITING_USER", "WAITING"} and time.time() >= job.get("deadline", float("inf")):
                job["error"] = "Gemini no devolvió un JSON dentro del tiempo configurado"
                write_state(path, report, "EXPIRED")
            if job["state"] in ACTIVE:
                occupied += 1
            if job["state"] == "QUEUED" and time.time() >= job.get("retry_at", 0):
                pending.append((path, report))
        if downloads and (download_worker is None or not download_worker.is_alive()):
            path, report = min(downloads, key=lambda item: item[1]["web_job"]["created"])
            job = report["web_job"]
            job["download_attempts"] += 1
            job.pop("error", None)
            write_state(path, report, "DOWNLOADING")
            download_worker = threading.Thread(target=download_youtube, args=(path, report), daemon=True)
            download_worker.start()
    for path, report in sorted(pending, key=lambda item: item[1]["web_job"]["created"]):
        if occupied >= settings.gemini_max_inflight:
            break
        _process_queued(path, report)
        occupied += 1


def _process_queued(path, report):
    job = report["web_job"]
    try:
        clip = path.with_suffix(".mp4")
        clip_duration(report)
        if not clip.is_file() or not clip.stat().st_size:
            raise ValueError("No se encuentra el MP4 completo")
        job["attempts"] += 1
        job.pop("error", None)
        job.pop("retry_at", None)
        if not job.get("token"):
            job["token"] = generate_token()
        write_state(path, report, "READY")
    except Exception as exc:
        job["error"] = str(exc) if isinstance(exc, ValueError) else f"Error local: {type(exc).__name__}"
        job["retry_at"] = time.time() + min(300, 10 * 2 ** min(job["attempts"], 5))
        write_state(path, report, job["state"])


def start_worker():
    global worker
    if worker and worker.is_alive():
        return
    stop_event.clear()

    def run():
        while not stop_event.is_set():
            try:
                tick()
            except Exception:
                LOGGER.exception("Error local en la cola de Gemini Web Local")
            stop_event.wait(settings.gemini_result_poll_seconds)

    worker = threading.Thread(target=run, name="gemini-web-local-queue", daemon=True)
    worker.start()


def stop_worker():
    stop_event.set()


def snapshot(report):
    job = report.get("web_job")
    if not job:
        return None
    return {key: job.get(key) for key in (
        "state", "created", "attempts", "retry_at", "deadline", "error", "timestamps",
    )}


def claim_next(lease_seconds=1800,worker_id=None):
    """Claim one READY MP4 for a single Hermes UI worker; queue remains durable."""
    with LOCK:
        if worker_id is not None and (not isinstance(worker_id,str) or not re.fullmatch(r'[0-9a-f]{48}',worker_id)):
            raise ValueError('Identificador de worker inválido')
        active=[(p,r) for p,r in jobs() if (r.get('web_job') or {}).get('state')=='AGENT_WORKING']
        if active:
            path,report=active[0]
            job=report['web_job']
            if worker_id and job.get('agent_worker_id')==worker_id:
                job['agent_lease_until']=time.time()+lease_seconds
                atomic_json(path,report)
                return claimed_job(path,report)
            return None
        candidates = sorted(
            ((path, report) for path, report in jobs()
             if (report.get("web_job") or {}).get("state") == "READY"),
            key=lambda item: (item[1].get("web_job") or {}).get("created", 0),
        )
        available=[]
        for path,report in candidates:
            if not path.with_suffix('.mp4').is_file():
                report['web_job']['error']='El MP4 no está disponible; se conserva el trabajo y continúa la cola'
                write_state(path,report,'AWAITING_USER')
            else:available.append((path,report))
        candidates=available
        # A single browser UI session handles one file at a time. Other matches
        # stay READY while recording continues and are claimed after this result.
        if any((report.get("web_job") or {}).get("state") == "AGENT_WORKING" for _, report in jobs()):
            return None
        if not candidates:
            return None
        path, report = candidates[0]
        job = report["web_job"]
        if not job.get("token"):
            job["token"] = generate_token()
        claim_id = secrets.token_hex(24)
        job["agent_claim_id"] = claim_id
        if worker_id:job['agent_worker_id']=worker_id
        job["agent_lease_until"] = time.time() + lease_seconds
        job["error"] = None
        write_state(path, report, "AGENT_WORKING")
        return claimed_job(path,report)


def claimed_job(path,report):
    job=report['web_job']
    return {'id':path.stem,'clipPath':str(path.with_suffix('.mp4').resolve()),
        'durationSeconds':clip_duration(report),'claimId':job['agent_claim_id'],
        'prompt':prompt(path,report),'state':'AGENT_WORKING','checkpoint':job.get('agent_checkpoint') or {},'generation':job.get('agent_generation',0)}


def checkpoint_agent_job(path,claim_id,checkpoint):
    from integrations.bridge_recovery import conversation_url
    allowed={'phase','conversationUrl','previousResponses','previousDigest','reviewRound','sendIntent','submitted'}
    if not isinstance(checkpoint,dict) or checkpoint.keys()-allowed:raise ValueError('Checkpoint inválido')
    if checkpoint.get('phase') not in {None,'UPLOADED','AUTO_PENDING','AUTO_DONE','FULL_PENDING','FULL_DONE','REVIEW_PENDING'}:raise ValueError('Fase inválida')
    if checkpoint.get('conversationUrl') and not conversation_url(checkpoint['conversationUrl']):raise ValueError('Conversación inválida')
    for key in ('previousResponses','reviewRound'):
        if key in checkpoint and (type(checkpoint[key]) is not int or not 0<=checkpoint[key]<=10000):raise ValueError('Contador inválido')
    for key in ('sendIntent','submitted'):
        if key in checkpoint and type(checkpoint[key]) is not bool:raise ValueError('Estado inválido')
    with LOCK:
        report=read_json(path);job=report.get('web_job') or {}
        if job.get('state')!='AGENT_WORKING' or not secrets.compare_digest(str(job.get('agent_claim_id','')),str(claim_id or '')):
            raise ValueError('El trabajo no está reclamado por este puente')
        previous=job.get('agent_checkpoint') or {}
        previous.update(checkpoint)
        if previous.get('conversationUrl'):previous['conversationUrl']=conversation_url(previous['conversationUrl'])
        job.update(agent_checkpoint=previous,agent_lease_until=time.time()+1800,agent_heartbeat=time.time())
        atomic_json(path,report)
        return previous


def complete_agent_job(path, claim_id, raw):
    with LOCK:
        report = read_json(path)
        job = report.get("web_job") or {}
        from integrations.bridge_recovery import digest
        if isinstance(raw,dict) and job.get('agent_completed_claim')==claim_id and job.get('agent_completed_digest')==digest(raw):
            return
        if job.get("state") != "AGENT_WORKING" or not secrets.compare_digest(
            str(job.get("agent_claim_id", "")), str(claim_id or "")
        ):
            raise ValueError("El trabajo no está reclamado por este Hermes")
        if not isinstance(raw, dict):
            raise ValueError("Gemini debe devolver un objeto JSON")
        if raw.get('matchId')!=path.stem or raw.get('replyToken')!=job.get('token'):
            raise ValueError('El JSON no corresponde a este partido y solicitud')
        atomic_json(local_inbox(path),raw)
        job.update(agent_completed_claim=claim_id,agent_completed_digest=digest(raw))
        job.pop('agent_claim_id',None);job.pop('agent_lease_until',None)
        write_state(path,report,'RECEIVED')


def fail_agent_job(path, claim_id, error, *,recoverable=False,needs_user=False):
    with LOCK:
        report = read_json(path)
        job = report.get("web_job") or {}
        if job.get("state") != "AGENT_WORKING" or not secrets.compare_digest(
            str(job.get("agent_claim_id", "")), str(claim_id or "")
        ):
            raise ValueError("El trabajo no está reclamado por este Hermes")
        job.pop("agent_claim_id", None)
        job.pop("agent_lease_until", None)
        job["agent_failures"] = job.get("agent_failures", 0) + 1
        job["error"] = str(error)[:500] or "Hermes no pudo completar el envío a Gemini Web"
        job["retry_at"] = time.time() + min(300, 10 * 2 ** min(job["agent_failures"], 5))
        checkpoint=job.get('agent_checkpoint') or {}
        ambiguous=checkpoint.get('sendIntent') and not checkpoint.get('conversationUrl')
        hold=needs_user or job['agent_failures']>=5 or (recoverable and ambiguous)
        if not recoverable and str(error).startswith(('Envio realizado','Revision agotada')):hold=True
        if recoverable and ambiguous:job['error']='Envío sin conversación recuperable; se conserva pendiente para evitar duplicarlo'
        write_state(path, report, 'AWAITING_USER' if hold else 'QUEUED')


def prompt(path, report, *, video_number=None):
    job = report.get("web_job") or {}
    if not job.get("token"):
        raise ValueError("El partido no tiene token generado")
    clip = path.with_suffix(".mp4")
    if not clip.is_file():
        raise ValueError("El MP4 aún no está disponible")
    from integrations.drive_bridge import instructions
    text = instructions(path.stem, job["token"], clip_duration(report), downloadable=video_number is not None, video_number=video_number)
    if report.get('raw_analysis'):
        from integrations.scouting_quality import quality_report
        review = quality_report(report['raw_analysis'], clip_duration(report))
        text += "\nREVISIÓN DE UN INFORME ANTERIOR: vuelve a comprobar especialmente estas rutas; no asumas que los valores anteriores son ciertos: " + ", ".join(review['unresolvedPaths'])
    return text


def mark_submitted(path):
    with LOCK:
        report = read_json(path)
        job = report.get("web_job") or {}
        if job.get("state") not in {"READY", "AWAITING_USER", "INVALID", "EXPIRED"}:
            raise ValueError("El partido no está disponible para marcar un envío")
        occupied = sum((other.get("web_job") or {}).get("state") in ACTIVE for _, other in jobs())
        if occupied >= settings.gemini_max_inflight:
            raise ValueError("La cola alcanzó el límite de trabajos activos")
        job["deadline"] = time.time() + settings.gemini_result_timeout_seconds
        job.pop("error", None)
        job.pop("retry_at", None)
        write_state(path, report, "WAITING")


def mark_awaiting_user(path):
    with LOCK:
        report = read_json(path)
        job = report.get("web_job") or {}
        if job.get("state") != "READY":
            raise ValueError("El partido debe estar en estado READY")
        write_state(path, report, "AWAITING_USER")


def store_result(path, raw):
    with LOCK:
        report = read_json(path)
        job = report.get("web_job") or {}
        if job.get("state") not in {"READY", "AGENT_WORKING", "AWAITING_USER", "WAITING", "RECEIVED", "INVALID", "EXPIRED"}:
            raise ValueError("El partido no admite resultados en su estado actual")
        if not isinstance(raw, dict) or raw.get("matchId") != path.stem or raw.get("replyToken") != job["token"]:
            raise ValueError("El JSON no corresponde a este partido y solicitud")
        atomic_json(local_inbox(path), raw)
        job.pop("agent_claim_id", None)
        job.pop("agent_lease_until", None)
        write_state(path, report, "RECEIVED")


def retry_job(path):
    with LOCK:
        report = read_json(path)
        job = report.get("web_job") or {}
        if job.get("state") == "DOWNLOAD_FAILED":
            job.pop("error", None)
            write_state(path, report, "DOWNLOAD_PENDING")
            return "DOWNLOAD_PENDING"
        if job.get("state") not in {"INVALID", "EXPIRED", "READY", "AWAITING_USER"}:
            raise ValueError("El partido no se puede reintentar en su estado actual")
        job.pop("error", None)
        job.pop("retry_at", None)
        job["attempts"] += 1
        new_agent_generation(job)
        write_state(path, report, "QUEUED")
        return "QUEUED"


def open_gemini_web_url():
    return "https://gemini.google.com/app"


def queue_quality_review(path):
    """Request one revision per prompt version without deleting the saved observation."""
    from integrations.scouting_quality import PROMPT_VERSION, quality_report
    with LOCK:
        report = read_json(path)
        job = report.get('web_job') or {}
        if job.get('state') != 'VALIDATED' or not report.get('raw_analysis'):
            return False
        if job.get('quality_review_version') == PROMPT_VERSION:
            return False
        report['quality_review'] = quality_report(report['raw_analysis'], clip_duration(report))
        job['quality_review_version'] = PROMPT_VERSION
        job.pop('error', None)
        job.pop('retry_at', None)
        new_agent_generation(job)
        write_state(path, report, 'QUEUED')
        return True


def new_agent_generation(job):
    if job.get('agent_checkpoint'):
        job['agent_checkpoint_history']=(job.get('agent_checkpoint_history',[])+[job['agent_checkpoint']])[-10:]
    job.pop('agent_checkpoint',None)
    job['agent_generation']=job.get('agent_generation',0)+1
