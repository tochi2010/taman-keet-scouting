import json
import math
import subprocess
from pathlib import Path
from uuid import uuid4

from fastapi import APIRouter, File, HTTPException, Request, UploadFile
from fastapi.responses import PlainTextResponse

from backend.config import ROOT, settings
from capture.service import capture_service
from capture.source import source_url
from capture.youtube import video_url
from integrations import gemini_inbox, web_queue_local
from integrations.drive_bridge import ID, MAX_RESULT_BYTES, atomic_json, read_json, reject_nonfinite
from integrations.manual_gemini import (
    assemble_team_parts, completed_clips, decode_gemini_result, mark_sent,
    number_clips, numbered_video, saved_team_parts, stage_team_part,
)

router = APIRouter(prefix="/api/gemini-web-local")
MAX_VIDEO_BYTES = web_queue_local.MAX_VIDEO_BYTES


def require_web_local():
    if not settings.gemini_web_local:
        raise HTTPException(409, "Selecciona GEMINI_WEB_LOCAL para usar la cola local")


def local_action(request):
    require_web_local()
    if request.headers.get("X-Scouting-Action") != "gemini-web-local" or request.headers.get("Origin") not in (
        None, f"http://127.0.0.1:{settings.port}", f"http://localhost:{settings.port}",
    ):
        raise HTTPException(403, "Esta acción debe iniciarse desde el panel local")


def require_hermes(request):
    require_web_local()
    if request.headers.get("X-Scouting-Agent") != "hermes-local-bridge" or request.headers.get("Origin") not in (
        None, f"http://127.0.0.1:{settings.port}", f"http://localhost:{settings.port}",
    ):
        raise HTTPException(403, "Agente local no autorizado")


def report_path(match_id):
    require_web_local()
    if not ID.fullmatch(match_id):
        raise HTTPException(404, "Partido no encontrado")
    path = ROOT / settings.recordings_dir / f"{match_id}.json"
    if not path.is_file() or not web_queue_local.is_web_report(read_json(path)):
        raise HTTPException(404, "Partido de Gemini Web Local no encontrado")
    return path


def require_manual_import(request):
    if request.headers.get("X-Scouting-Action") != "gemini-manual-import" or request.headers.get("Origin") not in (
        None, "http://127.0.0.1:5173", "http://localhost:5173",
        f"http://127.0.0.1:{settings.port}", f"http://localhost:{settings.port}",
    ):
        raise HTTPException(403, "Importa los archivos desde Scouting en esta computadora")


@router.post("/manual-inbox/scan")
def scan_manual_inbox(request: Request):
    require_manual_import(request)
    try:
        return gemini_inbox.scan(import_inbox_result)
    except OSError as exc:
        raise HTTPException(503, "No se pudo acceder a la carpeta de descargas de Scouting") from exc


def import_inbox_result(body):
    try:
        result = import_manual_result(body)
        if result["state"] == "VALIDATED":
            publish_validated_result(result["id"])
        return result
    except HTTPException as exc:
        raise ValueError(str(exc.detail)) from exc


@router.post("/manual-import")
async def import_manual_file(request: Request, publish: bool = False):
    require_web_local()
    require_manual_import(request)
    body = bytearray()
    async for chunk in request.stream():
        if len(body) + len(chunk) > MAX_RESULT_BYTES:
            raise HTTPException(413, "El JSON supera el máximo de 2 MB")
        body.extend(chunk)

    from starlette.concurrency import run_in_threadpool
    try:
        import_file = import_inbox_result if publish else import_manual_result
        return await run_in_threadpool(import_file, body)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc


def import_manual_result(body):
    match_id, payload = decode_gemini_result(body)
    path = report_path(match_id)
    if not path.with_suffix(".mp4").is_file():
        raise ValueError("No está el MP4 de este partido en la cola local")
    raw = json.loads(payload)
    robots = raw.get("robots")
    if not isinstance(robots, list) or len(robots) not in {1, 4}:
        raise ValueError("El JSON debe incluir un robot o los cuatro robots del partido")
    with web_queue_local.LOCK:
        report = read_json(path)
        job = report.get("web_job") or {}
        token = job.get("token")
        if not token or raw.get("replyToken") != token:
            raise ValueError("El archivo no corresponde al prompt de este MP4")
        if job["state"] == "VALIDATED":
            from capture.signal_scout import match_number

            analysis = report["analysis"]
            def same_roster(field):
                teams = raw.get(field)
                return (isinstance(teams, list) and all(type(team) is int for team in teams)
                        and sorted(teams) == sorted(analysis.get(field) or []))

            if (
                match_number(raw.get("matchNumber")) not in (None, analysis.get("matchNumber"))
                or not all(same_roster(field) for field in ("redTeams", "blueTeams"))
            ):
                raise ValueError(f"Este MP4 ya está asociado al partido {analysis.get('matchNumber')}. El JSON indica otro partido o equipos distintos.")
            return {"id": match_id, "state": "VALIDATED"}
        if len(robots) == 1:
            stage_team_part(path.parent, match_id, token, raw)
            assembled, missing = assemble_team_parts(saved_team_parts(path.parent, match_id, token))
            if assembled is None:
                return {"id": match_id, "state": "PARTIAL", "missing": missing}
            raw = json.loads(assembled)
        web_queue_local.store_result(path, raw)
        report = read_json(path)
        web_queue_local.accept_pending(path, report)
        job = report["web_job"]
        return {"id": match_id, "state": job["state"], "error": job.get("error")}


@router.get("/published")
def published_results():
    if not settings.gemini_web_local:
        return {"ids": []}
    return {"ids": [
        path.stem for path, report in web_queue_local.jobs()
        if report.get("scouting_published") and (report.get("web_job") or {}).get("state") == "VALIDATED"
    ]}


@router.post("/{match_id}/publish")
def publish_result(match_id: str, request: Request):
    if request.headers.get("X-Scouting-Action") == "gemini-manual-import":
        require_manual_import(request)
    else:
        local_action(request)
    return publish_validated_result(match_id)


def publish_validated_result(match_id):
    path = report_path(match_id)
    with web_queue_local.LOCK:
        report = read_json(path)
        if (report.get("web_job") or {}).get("state") != "VALIDATED":
            raise HTTPException(409, "El partido debe estar validado antes de enviarlo a Scouting")
        if (report.get("analysis") or {}).get("matchNumber") in (None, ""):
            raise HTTPException(422, "Falta el número de partido en el resultado validado")
        if not report.get("scouting_published"):
            report["scouting_published"] = True
            atomic_json(path, report)
    return {"id": match_id, "state": "PUBLISHED"}


def workspace_clips():
    directory = (ROOT / settings.recordings_dir).resolve()
    entries = completed_clips(directory)
    numbers, sent = number_clips(directory, [clip for clip, _ in entries])
    return entries, numbers, sent


@router.get("/workspace")
def manual_workspace():
    capture = capture_service.status()
    if not settings.gemini_web_local:
        return {"enabled": False, "capture": capture["status"], "active": capture["active"], "inbox": None, "clips": []}
    entries, numbers, sent = workspace_clips()
    clips = []
    for clip, _ in entries:
        try:
            report = read_json(clip.with_suffix(".json"))
        except (OSError, ValueError):
            continue
        if not isinstance(report, dict):
            continue
        job = report.get("web_job") or {}
        analysis = report.get("analysis") or {}
        state = job.get("state") or "UNQUEUED"
        parts = saved_team_parts(clip.parent, clip.stem, job["token"]) if job.get("token") else {}
        error = job.get("error")
        missing = []
        if parts and state not in {"VALIDATED", "RECEIVED"}:
            try:
                _, missing = assemble_team_parts(parts)
            except ValueError as exc:
                error = str(exc)
        clips.append({
            "id": clip.stem, "number": numbers[clip.stem], "state": state, "sent": clip.stem in sent,
            "promptReady": bool(job.get("token")), "received": 4 if state == "VALIDATED" else min(4, len(parts)),
            "missing": missing, "error": error, "published": bool(report.get("scouting_published")),
            "matchNumber": analysis.get("matchNumber"), "sourceUrl": source_url(report),
            "redTeams": analysis.get("redTeams"), "blueTeams": analysis.get("blueTeams"),
            "redScore": analysis.get("redScore"), "blueScore": analysis.get("blueScore"),
        })
    inbox = gemini_inbox.inbox_folder()
    return {
        "enabled": True, "capture": capture["status"], "active": capture["active"],
        "captureMessage": capture["logs"][-1]["message"] if capture["logs"] else None,
        "inbox": str(inbox) if inbox else None, "clips": sorted(clips, key=lambda item: item["number"]),
    }


def workspace_clip(match_id):
    path = report_path(match_id)
    clip = path.with_suffix(".mp4")
    _, numbers, _ = workspace_clips()
    if not clip.is_file() or match_id not in numbers:
        raise HTTPException(404, "El MP4 aún no está listo")
    return path, numbers[match_id]


@router.get("/workspace/{match_id}/prompt", response_class=PlainTextResponse)
def workspace_prompt(match_id: str):
    path, number = workspace_clip(match_id)
    try:
        prompt = web_queue_local.prompt(path, read_json(path), video_number=number)
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from exc
    return PlainTextResponse(prompt, headers={"Cache-Control": "no-store"})


@router.post("/workspace/{match_id}/attachment")
def workspace_attachment(match_id: str, request: Request):
    require_manual_import(request)
    path, number = workspace_clip(match_id)
    clip = path.with_suffix(".mp4")
    try:
        attachment = numbered_video(clip, number, clip.parent / "partidos-numerados")
    except (OSError, ValueError):
        attachment = clip
    return {"path": str(attachment.resolve())}


@router.post("/workspace/{match_id}/sent")
def workspace_sent(match_id: str, sent: bool, request: Request):
    require_manual_import(request)
    path, _ = workspace_clip(match_id)
    mark_sent(path.parent, match_id, sent)
    return {"sent": sent}


@router.get("/setup")
def setup_status():
    require_web_local()
    return {
        "maxInflight": settings.gemini_max_inflight,
        "pollSeconds": settings.gemini_result_poll_seconds,
        "timeoutSeconds": settings.gemini_result_timeout_seconds,
        "geminiWebUrl": web_queue_local.open_gemini_web_url(),
    }


@router.get("/monitor-instructions", response_class=PlainTextResponse)
def monitor_instructions():
    require_web_local()
    return """Hermes procesa los MP4 locales de forma secuencial con la interfaz de Gemini Web. El análisis se realiza en Gemini Web con la sesión del usuario; el resultado vuelve a Captura AI por el puente localhost para validación."""


@router.get("/agent/next")
def hermes_next(request: Request):
    """Claim the oldest READY job for Hermes. The video remains on this PC."""
    require_hermes(request)
    try:return {"job": web_queue_local.claim_next(worker_id=request.headers.get('X-Scouting-Worker'))}
    except ValueError as exc:raise HTTPException(422,str(exc)) from exc


@router.post('/agent/{match_id}/checkpoint')
async def hermes_checkpoint(match_id:str,request:Request):
    require_hermes(request)
    body=await request.body()
    if len(body)>8192:raise HTTPException(413,'Checkpoint demasiado grande')
    try:
        payload=json.loads(body,parse_constant=reject_nonfinite)
        if not isinstance(payload,dict):raise ValueError('Checkpoint inválido')
        value=web_queue_local.checkpoint_agent_job(report_path(match_id),payload.get('claimId'),payload.get('checkpoint'))
    except (ValueError,TypeError) as exc:raise HTTPException(409,str(exc)) from exc
    return {'checkpoint':value}


@router.post("/agent/{match_id}/complete", status_code=202)
async def hermes_complete(match_id: str, request: Request):
    require_hermes(request)
    body = await request.body()
    if len(body) > MAX_RESULT_BYTES:
        raise HTTPException(413, "El JSON supera el máximo de 2 MB")
    try:
        payload = json.loads(body, parse_constant=reject_nonfinite)
        if not isinstance(payload, dict) or not isinstance(payload.get("result"), dict):
            raise ValueError("Se requiere el objeto {claimId, result}")
    except (ValueError, RecursionError) as exc:
        raise HTTPException(422, "Se requiere JSON válido con claimId y result") from exc
    try:
        web_queue_local.complete_agent_job(report_path(match_id), payload.get("claimId"), payload["result"])
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    return {"state": "RECEIVED"}


@router.post('/agent/{match_id}/autonomous',status_code=202)
async def hermes_autonomous(match_id:str,request:Request):
    """Accept preliminary observations without completing the full-match lease."""
    require_hermes(request)
    body=bytearray()
    async for chunk in request.stream():
        if len(body)+len(chunk)>MAX_RESULT_BYTES:raise HTTPException(413,'Resultado demasiado grande')
        body.extend(chunk)
    try:
        raw=json.loads(body,parse_constant=reject_nonfinite)
        if not isinstance(raw,dict) or not isinstance(raw.get('result'),dict):raise ValueError('Falta result')
        path=report_path(match_id)
        with web_queue_local.LOCK:
            report=read_json(path)
            job=report.get('web_job') or {}
            import secrets
            if job.get('state')!='AGENT_WORKING' or not secrets.compare_digest(str(job.get('agent_claim_id','')),str(raw.get('claimId') or '')):
                raise HTTPException(409,'Este agente no tiene el trabajo activo')
            from integrations.autonomous_exchange import accept
            return accept(path,report,raw['result'],web_queue_local.clip_duration(report),job['token'])
    except (ValueError,KeyError,TypeError) as exc:raise HTTPException(422,str(exc)) from exc


@router.post("/agent/{match_id}/fail", status_code=202)
async def hermes_fail(match_id: str, request: Request):
    require_hermes(request)
    try:
        payload = await request.json()
        if not isinstance(payload, dict):
            raise ValueError
    except (ValueError, json.JSONDecodeError) as exc:
        raise HTTPException(422, "Se requiere JSON con claimId y error") from exc
    try:
        web_queue_local.fail_agent_job(report_path(match_id), payload.get("claimId"), payload.get("error", ""),recoverable=payload.get('recoverable') is True,needs_user=payload.get('needsUser') is True)
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from exc
    return {"state": "QUEUED"}


@router.get("/{match_id}/prompt", response_class=PlainTextResponse)
def match_prompt(match_id: str):
    path = report_path(match_id)
    try:
        prompt = web_queue_local.prompt(path, read_json(path))
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from exc
    return PlainTextResponse(prompt, headers={"Cache-Control": "no-store"})


@router.post("/{match_id}/submitted")
def submitted(match_id: str, request: Request):
    local_action(request)
    try:
        web_queue_local.mark_submitted(report_path(match_id))
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from exc
    return {"state": "WAITING"}


@router.post("/{match_id}/awaiting-user")
def awaiting_user(match_id: str, request: Request):
    local_action(request)
    try:
        web_queue_local.mark_awaiting_user(report_path(match_id))
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from exc
    return {"state": "AWAITING_USER"}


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
        await run_in_threadpool(web_queue_local.store_result, report_path(match_id), raw)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    return {"state": "RECEIVED"}


@router.post("/{match_id}/retry", status_code=202)
def retry_job(match_id: str, request: Request):
    local_action(request)
    try:
        state = web_queue_local.retry_job(report_path(match_id))
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from exc
    return {"state": state}


@router.post("/enqueue-youtube", status_code=202)
def enqueue_youtube(request: Request, url: str, start: int | None = None, end: int | None = None):
    local_action(request)
    try:
        url = video_url(url)
        if (start is None) != (end is None) or (
            start is not None and not (0 <= start < end and end - start < 3600)
        ):
            raise ValueError("Indica inicio y fin en segundos. El tramo debe durar menos de una hora.")
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    match_id = f"partido_{uuid4().hex[:12]}"
    path = ROOT / settings.recordings_dir / f"{match_id}.json"
    web_queue_local.enqueue_youtube(path, url, start, end)
    return {"id": match_id, "state": "DOWNLOAD_PENDING"}


@router.post("/enqueue-clip", status_code=202)
def enqueue_clip(request: Request, file: UploadFile = File(...)):
    require_web_local()
    if request.headers.get("X-Scouting-Action") == "gemini-manual-import":
        require_manual_import(request)
    else:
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
            web_queue_local.enqueue(clip.with_suffix(".json"), {
                "source": "MP4 importado local", "clip": str(clip), "clip_duration": duration,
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
