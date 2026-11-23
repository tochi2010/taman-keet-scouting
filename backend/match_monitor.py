"""Small, safe monitoring projections for each saved match clip.

Only report evidence that really exists. Neither stage labels nor AI suggestions
are official score/robot attribution. No secrets or video file system paths leave
this API.
"""
from __future__ import annotations

from pathlib import Path


def _steps(report):
    stage = str(report.get("analysis_stage") or "")
    active = report.get("status") == "ANALYZING"
    local = report.get("local_vision") or {}
    lp = report.get("local_vision_progress") or {}
    phases = report.get("phase_observations") or []
    windows = (report.get("window_checkpoint") or {}).get("records") or []
    nvidia = report.get("nvidia_review") or {}
    plans = [
        ("clip", "Recorte del partido", "done"),
        ("local", "OpenCV · HIVE", "pending"),
        ("overview", "Identificación y marcador", "pending"),
        ("phases", "Fases y jugadas", "pending"),
        ("nvidia", "Revisión NVIDIA", "pending"),
        ("result", "Informe para revisión", "pending"),
    ]
    states = dict((key, status) for key, _, status in plans)
    if lp.get("state") == "RUNNING" and active and "Visión local" in stage:
        states["local"] = "active"
    elif local:
        states["local"] = "attention" if local.get("status") in {"CALIBRATION_REQUIRED", "FAILED", "NEEDS_REVIEW"} else "done"
    if report.get("raw_analysis") or report.get("analysis"):
        states["overview"] = "done"
    elif active and "Lectura general" in stage:
        states["overview"] = "active"
    if report.get("analysis"):
        states["phases"] = "done"
    elif phases or windows:
        states["phases"] = "active" if active else "attention"
    elif active and any(word in stage for word in (
        "Parrilla", "Autónomo", "TeleOp", "Endgame", "subjetivo", "tramo",
    )):
        states["phases"] = "active"
    if nvidia:
        states["nvidia"] = "attention" if nvidia.get("status") == "FAILED" else "done"
    elif active and "Revisión NVIDIA" in stage:
        states["nvidia"] = "active"
    if report.get("reviewed_analysis") or report.get("analysis") and not active:
        states["result"] = "attention"  # human validation remains mandatory
    elif active and stage == "Completado":
        states["result"] = "active"
    if report.get("status") in {"AI_FAILED", "WAITING_RETRY"}:
        for key, value in states.items():
            if value == "active":
                states[key] = "attention"
    return [{"id": key, "label": label, "status": states[key]} for key, label, _ in plans]


def build_match_monitor(report_id: str, report: dict, clip: Path) -> dict:
    analysis = report.get("reviewed_analysis") or report.get("analysis") or report.get("raw_analysis") or {}
    official = report.get("official_review") or {}
    local = report.get("local_vision") or {}
    local_progress = report.get("local_vision_progress") or {}
    nim = report.get("local_nim_review") or {}
    phases = report.get("phase_observations") or []
    windows = (report.get("window_checkpoint") or {}).get("records") or []
    counts = local.get("hive_counts_observed") or {"red": None, "blue": None}
    duration = None
    start, end = report.get("start_seconds"), report.get("results_seconds")
    if isinstance(start, (int, float)) and isinstance(end, (int, float)) and end >= start:
        duration = round(end - start, 2)
    scores = {}
    for side in ("red", "blue"):
        alliance = (official.get("alliances") or {}).get(side) or {}
        value = alliance.get("finalScore")
        if type(value) is int:
            scores[side] = {"value": value, "source": "official"}
        else:
            value = analysis.get(f"{side}Score")
            scores[side] = {
                "value": value if type(value) is int else None,
                "source": "AI pendiente de verificación" if type(value) is int else "unknown",
            }
    phase_rows = [
        {
            "phase": str(row.get("phase") or "Desconocida")[:70],
            "start": row.get("start"),
            "end": row.get("end"),
            "status": "error" if row.get("error") else "processed",
            "accepted_fields": sum(len(v) for v in (row.get("accepted") or {}).values()
                                   if isinstance(v, dict)),
        }
        for row in (phases or windows)[-30:]
        if isinstance(row, dict)
    ]
    raw_events = local.get("events") or []
    local_events = [{
        "type": str(e.get("type") or "Evento")[:40],
        "alliance": e.get("alliance"),
        "second": e.get("second"),
        "phase": e.get("phase"),
        "confidence": e.get("confidence"),
        "status": e.get("status", "needs_review"),
        "team_number": e.get("team_number"),
    } for e in raw_events[-100:] if isinstance(e, dict)]
    nim_events = [{
        "alliance": e.get("alliance"),
        "second": e.get("second"),
        "verdict": e.get("verdict"),
        "suggested_team_number": e.get("suggested_team_number"),
        "confidence": e.get("confidence"),
        "status": "needs_review",
    } for e in (nim.get("reviews") or [])[-30:] if isinstance(e, dict)]
    return {
        "id": report_id,
        "matchNumber": analysis.get("matchNumber"),
        "status": str(report.get("status") or "UNKNOWN"),
        "stage": str(report.get("analysis_stage") or "")[:180],
        "sourceType": "recorte",
        "videoAvailable": clip.is_file(),
        "clipDurationSeconds": duration,
        "updatedAt": report.get("monitor_updated_at"),
        "teams": {
            "red": analysis.get("redTeams") if isinstance(analysis.get("redTeams"), list) else [],
            "blue": analysis.get("blueTeams") if isinstance(analysis.get("blueTeams"), list) else [],
        },
        "scores": scores,
        "steps": _steps(report),
        "localVision": {
            "status": local.get("status", "NOT_RUN"),
            "missing": [str(x)[:100] for x in (local.get("missing") or [])][:8],
            "hiveCounts": counts,
            "events": local_events,
            "sceneCuts": local.get("scene_cuts"),
            "sampledFrames": local.get("sampled_frames"),
            "progress": {
                "state": local_progress.get("state"),
                "second": local_progress.get("second"),
                "duration": local_progress.get("duration"),
                "sampledFrames": local_progress.get("sampled_frames"),
                "eventCount": local_progress.get("event_count"),
            },
        },
        "phaseWindows": phase_rows,
        "windowCount": len(windows) if windows else len(phases),
        "liveVision": {key: value for key,value in (report.get("live_vision") or {}).items()
                       if key in ("status", "model_ready", "detector", "provider",
                                  "frames_processed", "dropped_segments", "robots_visible", "scene_cuts")},
        "nvidiaReview": {
            "status": (report.get("nvidia_review") or {}).get("status", "NOT_RUN"),
            "localEventReviewStatus": nim.get("status", "NOT_RUN"),
            "events": nim_events,
        },
        "pendingFields": [str(x)[:110] for x in (report.get("pending_fields") or [])][:100],
        "hasAnalysis": bool(report.get("analysis")),
        "retryAt": report.get("retry_at"),
    }
