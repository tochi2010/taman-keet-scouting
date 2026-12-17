import json, math, re, shutil, uuid
from datetime import datetime, timezone
from pathlib import Path
from threading import Lock
from fastapi import BackgroundTasks, FastAPI, HTTPException, UploadFile, File, Request, Depends
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from backend.config import ROOT, settings
from backend.twitch_setup import router as twitch_setup_router
from backend.web_bridge import router as web_router
from backend.web_bridge_local import import_inbox_result
from backend.web_bridge_local import router as web_local_router
from integrations import gemini_inbox
from integrations import web_queue
from integrations import web_queue_local
from integrations.google_exchange import connection_settings
from .db import connect, init_db, rows
from .schemas import EventCreate, MatchCreate, ObservationCreate, ReviewResolve
from .analytics import team_rankings
from .exporter import export_all
from .match_monitor import build_match_monitor
from integrations.ftcscout import discover_todays_events
from capture.service import capture_service
from capture.source import source_url
from capture.signal_scout import missing_match_fields, resume_pending_analyses, schedule_clip

app = FastAPI(title="Taman Keet AI Scout", version="0.1.0")
app.add_middleware(CORSMiddleware, allow_origins=["http://localhost:5173", "http://127.0.0.1:5173"], allow_methods=["*"], allow_headers=["*"])
from backend.scouting_api import router as scouting_router
app.include_router(scouting_router)
from backend.autonomous_api import router as autonomous_router
app.include_router(autonomous_router)
app.include_router(web_router)
app.include_router(web_local_router)
app.include_router(twitch_setup_router)
app.mount("/static", StaticFiles(directory=str(ROOT / "frontend")), name="static")

def now(): return datetime.now(timezone.utc).isoformat()
def one(sql, params=()):
    result = rows(sql, params)
    return result[0] if result else None

@app.on_event("startup")
def startup():
    init_db()
    from integrations.browser_manager import start_watchdog
    start_watchdog()
    from backend.scouting_store import reconcile
    reconcile()
    from capture.automated import start_worker
    start_worker()
    from capture.autonomous import start_worker as start_autonomous
    start_autonomous()
    if settings.gemini_web:
        web_queue.start_worker()
    if settings.gemini_web_local:
        web_queue_local.start_worker()
        gemini_inbox.start_worker(import_inbox_result)
    else:
        resume_pending_analyses(capture_service.log)

@app.on_event("shutdown")
def shutdown():
    from integrations.browser_manager import WATCH_STOP
    WATCH_STOP.set()
    from capture.autonomous import STOP as autonomous_stop, WORKER as autonomous_worker
    autonomous_stop.set()
    if autonomous_worker:
        autonomous_worker.join(timeout=2)
    from capture.automated import stop
    stop()
    from integrations.browser_manager import stop as stop_browser
    stop_browser()
    if settings.gemini_web:
        web_queue.stop_worker()
    if settings.gemini_web_local:
        gemini_inbox.stop_worker()
        web_queue_local.stop_worker()


def require_legacy():
    if settings.gemini_web or settings.gemini_web_local:
        raise HTTPException(409, "Este análisis solo está disponible en los modos anteriores")

@app.get("/", response_class=HTMLResponse)
def home(): return (ROOT / "frontend" / "index.html").read_text(encoding="utf-8")

@app.get("/api/health")
def health(): return {"ok": True, "service":"taman-keet-ai-scout", "mode":settings.analysis_mode,"scouting_sqlite":True}

@app.get("/api/status")
def status():
    return {"recordings":len(rows("SELECT id FROM recordings")), "matches":len(rows("SELECT id FROM matches")), "processed":len(rows("SELECT id FROM matches WHERE status='COMPLETED'")), "pending_reviews":len(rows("SELECT id FROM observations WHERE status='needs_review'")), "mode":settings.analysis_mode, "ffmpeg":shutil.which("ffmpeg") is not None}

@app.get("/api/providers")
def providers():
    if settings.gemini_web:
        config = connection_settings()
        return [
            {"name": "Gemini Web", "ready": True, "capabilities": ["Adjunto y envío manual en navegador"]},
            {"name": "Google Drive", "ready": config["driveFolder"] and config["oauthToken"], "capabilities": ["Subida de MP4"]},
            {"name": "Gmail", "ready": config["recipient"] and config["oauthToken"], "capabilities": ["Avisos automáticos"]},
        ]
    if settings.gemini_web_local:
        return [
            {"name": "Gemini Web Local", "ready": True, "capabilities": ["MP4 local · adjunto manual en navegador"]},
        ]
    return [{"name":"local","ready":True,"capabilities":["frames","metadata","rules","export"]},{"name":"gemini","ready":bool(settings.gemini_api_key),"capabilities":["video","images"]},{"name":"nvidia","ready":bool(settings.nvidia_api_key),"capabilities":["segunda revisión visual","conflictos","suplementos con evidencia"]},{"name":"twitch","ready":bool(settings.twitch_client_id and settings.twitch_client_secret),"capabilities":["live","vod"]}]

@app.get("/api/ftcscout/events/today")
def ftcscout_events():
    try: return {"events": discover_todays_events()}
    except Exception as exc: raise HTTPException(502, f"FTCScout no disponible: {exc}") from exc

@app.post("/api/streams/start")
def start_stream(url: str, name: str = "live", signal_mode: bool = False, event: str | None = None):
    event = event.strip().upper() if event else None
    if event and not re.fullmatch(r"[A-Z0-9]{1,24}", event):
        raise HTTPException(422, "Código de evento FTCScout inválido")
    try: return capture_service.start(url, name, signal_mode=signal_mode, event=event)
    except RuntimeError as exc: raise HTTPException(503, str(exc)) from exc

@app.post("/api/streams/stop")
def stop_stream(): return capture_service.stop()

@app.get("/api/streams/status")
def stream_status(): return capture_service.status()

@app.get("/api/streams/reports")
def stream_reports(all_reports: bool = False, web_only: bool = False, local_web_only: bool = False):
    folder = ROOT / settings.recordings_dir
    result = []
    paths = sorted(folder.glob("partido_*.json"), key=lambda file: file.stat().st_mtime, reverse=True)
    for path in paths if all_reports else paths[:20]:
        try:
            report = json.loads(path.read_text(encoding="utf-8"))
        except (ValueError, OSError):
            continue
        if web_only and not web_queue.is_web_report(report):
            continue
        if local_web_only and not web_queue_local.is_web_report(report):
            continue
        if (web_only or local_web_only) and not (web_queue.is_web_report(report) or web_queue_local.is_web_report(report)):
            continue
        analysis = report.get("analysis") or {}
        pending = missing_match_fields(report) if analysis else report.get("pending_fields", [])
        status = report["status"]
        if pending and status == "NEEDS_REVIEW":
            status = "INCOMPLETE"
        stage = report.get("analysis_stage")
        if report["status"] == "NEEDS_REVIEW" and not report.get("retry_at"):
            failures = sum("error" in item for item in report.get("phase_observations") or [])
            if failures:
                stage = f"Cobertura parcial · {failures} revisiones pendientes"
        web_job = web_queue.snapshot(report) if web_queue.is_web_report(report) else web_queue_local.snapshot(report)
        web_result = None
        job_state = (report.get("web_job") or {}).get("state")
        if job_state == "VALIDATED":
            web_result = {
                "redScore": analysis.get("redScore"), "blueScore": analysis.get("blueScore"),
                "redTeams": analysis.get("redTeams"), "blueTeams": analysis.get("blueTeams"),
            }
        result.append({
            "id": path.stem,
            "webJob": web_job,
            "webResult": web_result,
            "status": status,
            "pendingFields": pending,
            "stage": stage,
            "nextRetryAt": report.get("retry_at"),
            "matchNumber": analysis.get("matchNumber"),
            "sourceUrl": source_url(report),
            "sourceName": report.get("source_name"),
            "localNimReview": (report.get("local_nim_review") or {}).get("status", "NOT_RUN"),
            "localVision": {
                "status": (report.get("local_vision") or {}).get("status", "NOT_RUN"),
                "tipCount": len((report.get("local_vision") or {}).get("events") or []),
                "progress": {
                    "state": (report.get("local_vision_progress") or {}).get("state"),
                    "second": (report.get("local_vision_progress") or {}).get("second"),
                    "duration": (report.get("local_vision_progress") or {}).get("duration"),
                },
            },
            "videoAvailable": path.with_suffix(".mp4").is_file(),
        })
    return result

@app.get("/api/streams/reports/{report_id}")
def stream_report(report_id: str, compact: bool = False):
    path = signal_report_path(report_id)
    if compact:
        report = json.loads(path.read_text(encoding="utf-8"))
        return {key: report.get(key) for key in (
            "source", "analysis", "reviewed_analysis", "nvidia_review", "local_vision", "local_nim_review",
            "analysis_revisions", "official_review",
        )}
    report = json.loads(path.read_text(encoding="utf-8"))
    if web_queue.is_web_report(report):
        report["web_job"] = web_queue.snapshot(report)
        if report.get("raw_analysis"):
            report["raw_analysis"].pop("replyToken", None)
        return JSONResponse(report, headers={"Cache-Control": "no-store"})
    return FileResponse(path, media_type="application/json")


def signal_report_path(report_id: str):
    if not re.fullmatch(r"partido_[a-f0-9]{12}", report_id):
        raise HTTPException(404, "Informe no encontrado")
    path = ROOT / settings.recordings_dir / f"{report_id}.json"
    if not path.is_file():
        raise HTTPException(404, "Informe no encontrado")
    return path


report_retry_lock = Lock()


@app.get("/api/streams/reports/{report_id}/monitor")
def stream_report_monitor(report_id: str):
    """Single match polling snapshot. Does not expose provider prompts or keys."""
    path = signal_report_path(report_id)
    report = json.loads(path.read_text(encoding="utf-8"))
    report["monitor_updated_at"] = datetime.fromtimestamp(
        path.stat().st_mtime, timezone.utc
    ).isoformat()
    return build_match_monitor(report_id, report, path.with_suffix(".mp4"))


@app.get("/api/streams/reports/{report_id}/video")
def stream_report_video(report_id: str):
    path = signal_report_path(report_id).with_suffix(".mp4")
    if not path.is_file():
        raise HTTPException(404, "El clip aún no está disponible")
    # FileResponse supports HTTP Range for playback/seek without copying whole clips.
    return FileResponse(path, media_type="video/mp4")


@app.get("/api/streams/reports/{report_id}/processed-frame")
def stream_report_processed_frame(report_id: str, at: float | None = None):
    """Return a decoded clip frame with calibrated zones for legacy modes."""
    path = signal_report_path(report_id)
    require_legacy()
    clip = path.with_suffix(".mp4")
    if not clip.is_file():
        raise HTTPException(404, "El clip aún no está disponible")
    report = json.loads(path.read_text(encoding="utf-8"))
    at = (report.get("local_vision_progress") or {}).get("second", 0) if at is None else at
    if not isinstance(at, (int, float)) or not math.isfinite(at) or at < 0:
        raise HTTPException(422, "Segundo de video inválido")
    try:
        import cv2
        video = cv2.VideoCapture(str(clip))
        try:
            if not video.isOpened():
                raise ValueError("Clip no legible")
            fps = float(video.get(cv2.CAP_PROP_FPS))
            total = float(video.get(cv2.CAP_PROP_FRAME_COUNT))
            if fps <= 0 or not math.isfinite(fps):
                raise ValueError("FPS inválidos")
            last = (total - 1) / fps if math.isfinite(total) and total > 0 else at
            video.set(cv2.CAP_PROP_POS_MSEC, min(at, last) * 1000)
            ok, frame = video.read()
            if not ok:
                raise ValueError("No existe fotograma en ese segundo")
        finally:
            video.release()
        h, w = frame.shape[:2]
        # Draw in native frame coordinates; resize only after overlays.
        try:
            from capture.local_vision import DEFAULT_CONFIG
            config = json.loads(DEFAULT_CONFIG.read_text(encoding="utf-8")) if DEFAULT_CONFIG.is_file() else {}
        except (OSError, ValueError):
            config = {}
        colors = {"red": (80, 80, 240), "blue": (240, 170, 80)}
        for side, color in colors.items():
            spec = (config.get("hives") or {}).get(side) or {}
            roi = spec.get("roi")
            if not isinstance(roi, list) or len(roi) != 4:
                continue
            if not all(type(v) in (int, float) and math.isfinite(v) and 0 <= v <= 1 for v in roi):
                continue
            x1, y1, x2, y2 = roi
            if x2 <= x1 or y2 <= y1:
                continue
            a, b, c, d = int(x1*w), int(y1*h), int(x2*w), int(y2*h)
            cv2.rectangle(frame, (a, b), (c, d), color, 2)
            cv2.putText(frame, f"ROI HIVE {side.upper()} (calibrada)",
                        (a, max(16, b - 7)), cv2.FONT_HERSHEY_SIMPLEX,
                        0.55, color, 2, cv2.LINE_AA)
        cv2.putText(frame, f"Clip: {at:.1f}s | Vista OpenCV, no puntos oficiales",
                    (12, max(24, h-14)), cv2.FONT_HERSHEY_SIMPLEX,
                    0.55, (255, 255, 255), 2, cv2.LINE_AA)
        if w > 960:
            frame = cv2.resize(frame, (960, max(1, round(h * 960/w))))
        ok, encoded = cv2.imencode(".jpg", frame, [int(cv2.IMWRITE_JPEG_QUALITY), 72])
        if not ok:
            raise ValueError("No se pudo codificar la imagen")
        return Response(content=encoded.tobytes(), media_type="image/jpeg",
                        headers={"Cache-Control": "no-store"})
    except (OSError, ValueError) as exc:
        raise HTTPException(422, str(exc)) from exc



@app.get("/api/local-vision/config")
def local_vision_config():
    from capture.local_vision import DEFAULT_CONFIG
    if not DEFAULT_CONFIG.is_file():
        return {"ready": False, "reason": "Calibra ambos estados del HIVE desde un video con cámara fija"}
    config = json.loads(DEFAULT_CONFIG.read_text(encoding="utf-8"))
    # Return setup metadata only, never raw local paths.
    return {"ready": True, "hives": {side: bool((config.get("hives") or {}).get(side))
                                      for side in ("red", "blue")},
            "auto_start_seconds": config.get("auto_start_seconds")}


@app.post("/api/streams/reports/{report_id}/local-vision")
def run_local_vision(report_id: str):
    require_legacy()
    from capture.local_vision import analyze_clip
    path = signal_report_path(report_id)
    clip = path.with_suffix(".mp4")
    if not clip.is_file():
        raise HTTPException(404, "Video no disponible")
    from capture.signal_scout import save_report
    with report_retry_lock:
        report = json.loads(path.read_text(encoding="utf-8"))
        if report.get("status") in {"ANALYZING", "QUEUED", "WAITING_RETRY"}:
            raise HTTPException(409, "Este partido ya tiene un análisis en curso o programado")
        report["local_vision_progress"] = {"state": "RUNNING", "second": 0, "sampled_frames": 0}
        save_report(path, report)

    def progress(update):
        with report_retry_lock:
            latest = json.loads(path.read_text(encoding="utf-8"))
            latest["local_vision_progress"] = update
            save_report(path, latest)

    try:
        result = analyze_clip(clip, progress=progress)
    except (OSError, ValueError) as exc:
        progress({"state": "FAILED"})
        raise HTTPException(422, str(exc)) from exc
    with report_retry_lock:
        report = json.loads(path.read_text(encoding="utf-8"))
        report["local_vision"] = result
        report["local_vision_progress"]["state"] = (
            "SKIPPED" if result["status"] == "CALIBRATION_REQUIRED" else "COMPLETED"
        )
        save_report(path, report)
    return result


@app.post("/api/streams/reports/{report_id}/review-local-with-nim")
def review_local_with_nim(report_id: str):
    require_legacy()
    if not settings.nvidia_api_key:
        raise HTTPException(503, "Configura NVIDIA_API_KEY localmente")
    path = signal_report_path(report_id)
    clip = path.with_suffix(".mp4")
    if not clip.is_file():
        raise HTTPException(404, "Clip no disponible")
    with report_retry_lock:
        report = json.loads(path.read_text(encoding="utf-8"))
        candidates = (report.get("local_vision") or {}).get("review_candidates") or []
        if not candidates:
            raise HTTPException(409, "No hay candidatos locales para revisión NVIDIA")
        # Do not silently reuse more quota when a review is already saved.
        if (report.get("local_nim_review") or {}).get("status") == "NEEDS_REVIEW":
            return report["local_nim_review"]
    from integrations.nvidia import review_local_hive_candidates
    try:
        reviewed = review_local_hive_candidates(clip, candidates)
    except (ValueError, RuntimeError, OSError) as exc:
        raise HTTPException(502, str(exc)) from exc
    except Exception as exc:
        # Network errors remain explicit; never replace them with fabricated results.
        raise HTTPException(502, "NVIDIA no respondió a la revisión local") from exc
    with report_retry_lock:
        latest = json.loads(path.read_text(encoding="utf-8"))
        latest["local_nim_review"] = reviewed
        from capture.signal_scout import save_report
        save_report(path, latest)
    return reviewed


@app.post("/api/streams/reports/{report_id}/retry", status_code=202)
def retry_stream_report(report_id: str, background_tasks: BackgroundTasks):
    path = signal_report_path(report_id)
    clip = path.with_suffix(".mp4")
    if not clip.is_file():
        raise HTTPException(404, "El recorte ya no está disponible")
    with report_retry_lock:
        report = json.loads(path.read_text(encoding="utf-8"))
        if web_queue.is_web_report(report):
            raise HTTPException(409, "Usa las acciones del partido en el panel Gemini Web")
        if settings.gemini_web and report.get("analysis"):
            raise HTTPException(409, "El informe previo se conserva")
        if report["status"] not in {"AI_FAILED", "LOCAL_TEST", "NEEDS_REVIEW", "INCOMPLETE"}:
            raise HTTPException(409, "El informe ya se está analizando o está listo")
        if report.get("error"):
            report.setdefault("previous_errors", []).append(report["error"])
        report.pop("error", None)
        if not schedule_clip(clip, path, report, capture_service.log):
            raise HTTPException(409, "Este informe ya tiene un análisis o reintento programado")
    return {"id": report_id, "status": "QUEUED"}

@app.get("/api/streams/frame")
def stream_frame():
    info=capture_service.status()
    source = capture_service.preview or info["output"]
    if not source: raise HTTPException(404, "No hay captura activa")
    try:
        import cv2
        cap=cv2.VideoCapture(str(ROOT / source))
        cap.set(cv2.CAP_PROP_POS_FRAMES, max(0, int(cap.get(cv2.CAP_PROP_FRAME_COUNT))-1))
        ok, frame=cap.read(); cap.release()
        if not ok: raise ValueError("Aún no hay un frame disponible")
        ok, encoded=cv2.imencode('.jpg', frame, [int(cv2.IMWRITE_JPEG_QUALITY), 75])
        if not ok: raise ValueError("No se pudo codificar el frame")
        return Response(content=encoded.tobytes(), media_type="image/jpeg")
    except Exception as exc: raise HTTPException(404, str(exc)) from exc

@app.post("/api/ai/analyze-current-frame")
def analyze_current_frame(persist: bool = False, match_id: int | None = None):
    require_legacy()
    info=capture_service.status()
    if not info["output"]: raise HTTPException(404, "No hay captura disponible")
    try:
        import cv2
        cap=cv2.VideoCapture(str(ROOT / info["output"]))
        cap.set(cv2.CAP_PROP_POS_FRAMES, max(0, int(cap.get(cv2.CAP_PROP_FRAME_COUNT))-1))
        ok, frame=cap.read(); cap.release()
        if not ok: raise ValueError("No hay frame disponible")
        ok, encoded=cv2.imencode('.jpg', frame, [int(cv2.IMWRITE_JPEG_QUALITY), 80])
        if not ok: raise ValueError("No se pudo codificar el frame")
        from integrations.gemini import analyze_image
        analysis=analyze_image(encoded.tobytes())
        persisted=0
        if persist:
            latest=one("SELECT m.id FROM matches m JOIN recordings r ON r.id=m.recording_id WHERE m.id=? AND r.path=?",(match_id,str(info["output"]))) if match_id is not None else None
            if not latest: raise ValueError("Indica un match_id de esta grabación para guardar observaciones")
            if latest:
                conn=connect()
                fields={"leave":"LEAVE","park":"PARK","launch_attempts":"LAUNCH_ATTEMPT","hive_tips":"HIVE_TIP","garden_elements":"GARDEN","launch_accuracy":"LAUNCH_ACCURACY","defense":"DEFENSE","flower_elements":"FLOWERS","flower_nectar":"NECTAR","end_park":"END_PARK"}
                for robot in analysis.get("robots",[]):
                    team=robot.get("team_number")
                    if not isinstance(team,int): continue
                    for field,action in fields.items():
                        value=robot.get(field)
                        if value is None: continue
                        conn.execute("INSERT INTO observations(match_id,team_number,alliance,action_type,value,phase,confidence,evidence_reference,model_id,status,created_at) VALUES(?,?,?,?,?,?,?,?,?,?,?)",(latest["id"],team,robot.get("alliance"),action,json.dumps(value),analysis.get("phase") or "unknown",float(robot.get("confidence") or 0),str(info["output"]),analysis.get("provider_model","gemini"),"needs_review",now()))
                        persisted+=1
                conn.commit(); conn.close()
        return {"provider":"gemini","model":analysis.get("provider_model","gemini"),"persisted_observations":persisted,"analysis":analysis}
    except Exception as exc: raise HTTPException(502, f"Análisis Gemini falló: {exc}") from exc

@app.post("/api/ai/pit/{team_number}")
def analyze_pit(team_number: int):
    require_legacy()
    if team_number != 21229: raise HTTPException(404, "Todavía no hay una fuente de pit verificada para este equipo")
    source="https://www.youtube.com/watch?v=lV66NXFngQs"
    evidence=("Descripción del vídeo del robot 21229 Quality Control publicado por FUN Robotics Network: "
              "toma de 4 pollen desde la pared, lanzamiento mientras se mueve y lanzador top spin con ángulo de salida ajustable. "
              "La descripción no especifica tren motriz, capacidad FLOWERS ni TIPs prometidos en Auto.")
    try:
        from integrations.gemini import analyze_pit_evidence
        return {"team_number":team_number,"source":source,**analyze_pit_evidence(team_number,evidence)}
    except Exception as exc: raise HTTPException(502,f"Análisis de pit falló: {exc}") from exc

@app.post("/api/events")
def create_event(payload: EventCreate):
    conn=connect()
    cur=conn.execute("INSERT INTO events(name,event_code,season,created_at) VALUES(?,?,?,?)",(payload.name,payload.event_code,payload.season,now()))
    conn.commit(); event_id=cur.lastrowid; conn.close()
    return one("SELECT * FROM events WHERE id=?",(event_id,))

@app.post("/api/vods/import")
async def import_vod(file: UploadFile = File(...), event_id: int | None = None):
    suffix=Path(file.filename or "video.bin").suffix.lower()
    if suffix not in {".mp4",".mkv",".mov",".webm",".avi"}: raise HTTPException(400,"Formato no soportado")
    target=ROOT/settings.recordings_dir/(f"{uuid.uuid4().hex}{suffix}")
    with target.open("wb") as out: shutil.copyfileobj(file.file,out)
    conn=connect()
    cur=conn.execute("INSERT INTO recordings(event_id,source,path,status,created_at) VALUES(?,?,?,?,?)",(event_id,"upload",str(target.relative_to(ROOT)),"READY",now()))
    conn.commit(); rid=cur.lastrowid; conn.close()
    return one("SELECT * FROM recordings WHERE id=?",(rid,))

@app.get("/api/recordings")
def recordings(): return rows("SELECT * FROM recordings ORDER BY id DESC")

@app.post("/api/matches/{match_id}/analyze")
def analyze_match(match_id:int):
    match=one("SELECT * FROM matches WHERE id=?",(match_id,))
    if not match: raise HTTPException(404,"Match no encontrado")
    recording=one("SELECT * FROM recordings WHERE id=?",(match["recording_id"],)) if match["recording_id"] else None
    metadata={"frames":None,"fps":None,"duration_seconds":None,"backend":"metadata-only"}
    if recording:
        require_legacy()
        try:
            import cv2
            cap=cv2.VideoCapture(str(ROOT / recording["path"]))
            metadata["frames"]=int(cap.get(cv2.CAP_PROP_FRAME_COUNT))
            metadata["fps"]=round(float(cap.get(cv2.CAP_PROP_FPS)),3)
            metadata["duration_seconds"]=round(metadata["frames"]/metadata["fps"],3) if metadata["fps"] else None
            metadata["backend"]="opencv-frame-reader"
            cap.release()
        except Exception as exc:
            metadata["error"]=str(exc)
    conn=connect()
    conn.execute("UPDATE matches SET status='NEEDS_REVIEW' WHERE id=?",(match_id,))
    conn.execute("INSERT INTO observations(match_id,action_type,value,phase,confidence,evidence_reference,model_id,status,created_at) VALUES(?,?,?,?,?,?,?,?,?)",(match_id,"VIDEO_FRAME_ANALYSIS",json.dumps(metadata),"SYSTEM",1 if metadata["frames"] is not None else 0,"recording:"+str(recording["path"] if recording else "none"),"opencv-metadata","needs_review",now()))
    conn.commit(); conn.close()
    return {"match_id":match_id,"metadata":metadata,"status":"NEEDS_REVIEW"}

@app.post("/api/matches")
def create_match(payload: MatchCreate):
    conn=connect()
    try:
        cur=conn.execute("INSERT INTO matches(recording_id,event_id,match_number,level,start_seconds,end_seconds,confidence,status,created_at,red_1,red_2,blue_1,blue_2) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",(payload.recording_id,payload.event_id,payload.match_number,payload.level,payload.start_seconds,payload.end_seconds,payload.confidence,"DETECTED",now(),payload.red_1,payload.red_2,payload.blue_1,payload.blue_2))
        conn.commit()
    except Exception as exc:
        conn.rollback(); raise HTTPException(409, f"Match duplicado o inválido: {exc}") from exc
    mid=cur.lastrowid; conn.close()
    return one("SELECT * FROM matches WHERE id=?",(mid,))

@app.get("/api/matches")
def matches(): return rows("SELECT * FROM matches ORDER BY id DESC")

@app.get("/api/matches/{match_id}")
def match_detail(match_id:int):
    match=one("SELECT * FROM matches WHERE id=?",(match_id,))
    if not match: raise HTTPException(404,"Match no encontrado")
    match["observations"]=rows("SELECT * FROM observations WHERE match_id=? ORDER BY timestamp_start,id",(match_id,))
    return match

@app.post("/api/matches/{match_id}/observations")
def create_observation(match_id:int, payload:ObservationCreate):
    if not one("SELECT id FROM matches WHERE id=?",(match_id,)): raise HTTPException(404,"Match no encontrado")
    conn=connect()
    cur=conn.execute("INSERT INTO observations(match_id,team_number,alliance,position,action_type,value,phase,timestamp_start,timestamp_end,confidence,evidence_reference,model_id,status,created_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)",(match_id,payload.team_number,payload.alliance,payload.position,payload.action_type,json.dumps(payload.value,ensure_ascii=False) if payload.value is not None else None,payload.phase,payload.timestamp_start,payload.timestamp_end,payload.confidence,payload.evidence_reference,payload.model_id,payload.status,now()))
    conn.commit(); oid=cur.lastrowid; conn.close()
    return one("SELECT * FROM observations WHERE id=?",(oid,))

@app.get("/api/reviews")
def reviews(): return rows("SELECT * FROM observations WHERE status='needs_review' ORDER BY id")

@app.post("/api/reviews/{observation_id}/resolve")
def resolve(observation_id:int, payload:ReviewResolve):
    if not one("SELECT id FROM observations WHERE id=?",(observation_id,)): raise HTTPException(404,"Observación no encontrada")
    status={"approved":"confirmed","corrected":"confirmed","discarded":"discarded"}[payload.decision]
    corrected=json.dumps(payload.corrected_value,ensure_ascii=False) if payload.corrected_value is not None else None
    conn=connect()
    conn.execute("UPDATE observations SET status=?, value=COALESCE(?,value) WHERE id=?",(status,corrected,observation_id))
    conn.execute("INSERT INTO validation_reviews(observation_id,decision,corrected_value,notes,created_at) VALUES(?,?,?,?,?)",(observation_id,payload.decision,corrected,payload.notes,now()))
    conn.commit(); conn.close()
    return one("SELECT * FROM observations WHERE id=?",(observation_id,))

@app.get("/api/teams")
def teams(): return rows("SELECT team_number, COUNT(*) observations, AVG(confidence) confidence FROM observations WHERE team_number IS NOT NULL GROUP BY team_number ORDER BY team_number")
@app.get("/api/rankings")
def rankings(): return team_rankings()
@app.post("/api/exports")
def exports(): return export_all()
@app.get("/api/system/metrics")
def metrics(): return {"status":status(),"providers":providers()}

@app.get('/control', response_class=HTMLResponse)
def automatic_control():
    import os
    from fastapi.responses import RedirectResponse
    return RedirectResponse(os.environ.get('TAMAN_KEET_FRONTEND','http://127.0.0.1:5173/?vista=automatica'))

def automatic_action(request: Request):
    allowed={f'http://{host}:{port}' for host in ('localhost','127.0.0.1') for port in (settings.port,5173)}
    if request.headers.get('X-Scouting-Action') != 'automatic-scouting' or request.headers.get('Origin') not in {None,*allowed}:
        raise HTTPException(403,'Inicia esta accion desde el panel local')

@app.post('/api/automatic/start',dependencies=[Depends(automatic_action)])
def automatic_start(url: str,event: str | None=None):
    from capture.automated import start
    try:
        result=start(url,event)
        from integrations.browser_manager import start as start_gemini
        start_gemini()
        return result
    except ValueError as exc:raise HTTPException(409,str(exc)) from exc

@app.get('/api/automatic/status')
def automatic_status():
    from capture.automated import jobs
    return jobs()

@app.post('/api/automatic/stop',dependencies=[Depends(automatic_action)])
def automatic_stop():
    from capture.automated import stop
    return stop()

@app.post('/api/automatic/segment/{job_id}',dependencies=[Depends(automatic_action)])
def automatic_segment(job_id: str,start: float,end: float):
    from capture.automated import jobs,make_clip
    for job in jobs():
        if job['id']==job_id:
            source=ROOT/settings.recordings_dir/'sessions'/job_id/'source.mp4'
            if not source.exists() or not 0<=start<end or end-start>3600 or end>job.get('duration_seconds',0):
                raise HTTPException(422,'Intervalo inválido o fuente no disponible')
            return {'match_id':make_clip(job,source,start,end)}
    raise HTTPException(404,'Sesión no encontrada')

@app.get('/api/automatic/bridge/status')
def bridge_status():
    from integrations import browser_manager
    value=browser_manager.status()
    value.update(running=browser_manager.PROCESS is not None and browser_manager.PROCESS.poll() is None,available=True,stopRequested=(browser_manager.HOME/'gemini-bridge-stop').exists())
    return value

@app.post('/api/automatic/bridge/start',dependencies=[Depends(automatic_action)])
def bridge_start():
    from integrations.browser_manager import start
    return start()

@app.post('/api/automatic/bridge/stop',dependencies=[Depends(automatic_action)])
def bridge_stop():
    from integrations.browser_manager import stop
    return stop()

@app.post('/api/automatic/bridge/repair',dependencies=[Depends(automatic_action)])
def bridge_repair():
    """Force full bridge reset: stop process, nuke Chrome profile, restart fresh."""
    from integrations.browser_manager import force_restart
    return force_restart()

@app.middleware('http')
async def packaged_frontend_api(request: Request, call_next):
    if request.scope['path'].startswith('/ai-api/'):
        request.scope['path']=request.scope['path'][7:]
        request.scope['raw_path']=request.scope['path'].encode()
    return await call_next(request)
