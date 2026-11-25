import json
import math
import subprocess
from pathlib import Path
from uuid import uuid4

from fastapi import APIRouter, File, HTTPException, Request, UploadFile
from fastapi.responses import PlainTextResponse

from backend.config import ROOT, settings
from integrations import web_queue
from integrations.drive_bridge import ID, MAX_RESULT_BYTES, read_json, reject_nonfinite
from integrations.google_exchange import connection_settings

router = APIRouter(prefix="/api/gemini-web")
MAX_VIDEO_BYTES = 2_000_000_000


def require_web():
    if not settings.gemini_web:
        raise HTTPException(409, "Selecciona GEMINI_WEB_DRIVE para usar la cola web")


def local_action(request):
    require_web()
    if request.headers.get("X-Scouting-Action") != "gemini-web" or request.headers.get("Origin") not in (
        None, f"http://127.0.0.1:{settings.port}", f"http://localhost:{settings.port}",
    ):
        raise HTTPException(403, "Esta acción debe iniciarse desde el panel local")


def report_path(match_id):
    require_web()
    if not ID.fullmatch(match_id):
        raise HTTPException(404, "Partido no encontrado")
    path = ROOT / settings.recordings_dir / f"{match_id}.json"
    if not path.is_file() or not web_queue.is_web_report(read_json(path)):
        raise HTTPException(404, "Partido de Gemini Web no encontrado")
    return path


@router.get("/setup")
def setup_status():
    require_web()
    return {
        **connection_settings(),
        "gmailMonitor": settings.gemini_gmail_monitor_enabled,
        "maxInflight": settings.gemini_max_inflight,
        "pollSeconds": settings.gemini_result_poll_seconds,
        "timeoutSeconds": settings.gemini_result_timeout_seconds,
    }


@router.get("/monitor-instructions", response_class=PlainTextResponse)
def monitor_instructions():
    require_web()
    return """Crea un monitor de Gmail que ejecute esta Tarea cuando llegue a Recibidos un correo
del remitente que autoricé, con el prefijo de asunto "[Tamán Keet] MP4 disponible:".
Antes de activarla, muéstrame el filtro from: y subject: para confirmarlo.

Usa exclusivamente el enlace de Drive del aviso. Comprueba si puedes ver los fotogramas
del MP4. Si solo accedes al nombre, metadatos o reproductor sin poder analizar sus imágenes,
escribe el motivo exacto en el hilo de la tarea y detente. No produzcas datos de scouting
en ese caso. No cambies los permisos ni uses servicios, modelos o APIs externos.
Si puedes analizar el MP4, usa el esquema y la correlación del aviso. Genera un archivo JSON
llamado <matchId>.json en el hilo. Si puedes guardarlo por tu cuenta en la subcarpeta privada
03_Resultados_JSON que yo configuré para este flujo, deposítalo allí. Si no puedes, déjalo
disponible para descargar en el hilo. No sobrescribas un resultado existente.
"""


@router.get("/{match_id}/prompt", response_class=PlainTextResponse)
def match_prompt(match_id: str):
    path = report_path(match_id)
    try:
        prompt = web_queue.prompt(path, read_json(path))
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from exc
    return PlainTextResponse(prompt, headers={"Cache-Control": "no-store"})


@router.post("/{match_id}/submitted")
def submitted(match_id: str, request: Request):
    local_action(request)
    try:
        web_queue.mark_submitted(report_path(match_id))
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from exc
    return {"state": "WAITING"}


@router.post("/{match_id}/retry-notice")
def retry_notice(match_id: str, request: Request):
    local_action(request)
    try:
        web_queue.retry_notice(report_path(match_id))
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from exc
    return {"state": "UPLOADED"}


@router.post("/{match_id}/result", status_code=202)
async def submit_result(match_id: str, request: Request):
    local_action(request)
    body = bytearray()
    async for chunk in request.stream():
        if len(body) + len(chunk) > MAX_RESULT_BYTES:
            raise HTTPException(413, "El JSON supera el máximo de 2 MB")
        body.extend(chunk)
    try:
        raw = json.loads(body, parse_constant=reject_nonfinite)
    except (ValueError, RecursionError) as exc:
        raise HTTPException(422, "Pega un objeto JSON válido, sin formato Markdown") from exc
    from starlette.concurrency import run_in_threadpool
    try:
        await run_in_threadpool(web_queue.store_result, report_path(match_id), raw)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    return {"state": "RECEIVED"}


@router.post("/enqueue-clip", status_code=202)
def enqueue_clip(request: Request, file: UploadFile = File(...)):
    local_action(request)
    if Path(file.filename or "").suffix.lower() != ".mp4":
        raise HTTPException(422, "Elige un MP4 de un solo partido")
    match_id = f"partido_{uuid4().hex[:12]}"
    directory = ROOT / settings.recordings_dir
    clip = directory / f"{match_id}.mp4"
    partial = clip.with_suffix(".upload")
    try:
        with partial.open("xb") as out:
            total = 0
            while chunk := file.file.read(1024 * 1024):
                total += len(chunk)
                if total > MAX_VIDEO_BYTES:
                    raise HTTPException(413, "El MP4 supera el máximo de 2 GB")
                out.write(chunk)
        info = subprocess.run(
            ["ffprobe", "-v", "error", "-show_entries", "format=duration:stream=codec_type",
             "-of", "json", str(partial)], check=True, capture_output=True, timeout=30,
        )
        metadata = json.loads(info.stdout)
        duration = float(metadata["format"]["duration"])
        has_video = any(stream.get("codec_type") == "video" for stream in metadata["streams"])
        if not has_video or not math.isfinite(duration) or not 0 < duration <= 3600:
            raise ValueError("Duración inválida")
        partial.replace(clip)
        try:
            web_queue.enqueue(clip.with_suffix(".json"), {
                "source": "MP4 importado", "clip": str(clip), "clip_duration": duration,
            })
        except OSError:
            clip.unlink(missing_ok=True)
            raise
    except FileNotFoundError as exc:
        raise HTTPException(503, "Se necesita ffprobe de FFmpeg para importar un MP4") from exc
    except (ValueError, KeyError, subprocess.SubprocessError) as exc:
        raise HTTPException(422, "El archivo no es un video válido de hasta una hora") from exc
    finally:
        partial.unlink(missing_ok=True)
    return {"id": match_id, "state": "QUEUED"}
