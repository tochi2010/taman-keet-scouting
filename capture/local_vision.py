"""Conservative, bounded-memory BIOBUZZ local video observations.

Calibration uses fixed-camera crops of each HIVE in its two stable states.
This is NOT a general robot detector and does not award official/individual points.
Unknown or occluded events remain unknown. No network calls are made here.
"""
import argparse
import json
import math
import time
from pathlib import Path

import cv2
import numpy as np

from backend.config import ROOT

DEFAULT_CONFIG = ROOT / "config" / "local_vision.json"
TEMPLATE_SIZE = (96, 96)
MAX_CANDIDATES = 12
MAX_EVENTS = 250


def _crop(frame, roi):
    if not isinstance(roi, list) or len(roi) != 4:
        raise ValueError("ROI debe tener cuatro coordenadas normalizadas")
    if any(not isinstance(v, (float, int)) or not math.isfinite(v) or v < 0 or v > 1 for v in roi):
        raise ValueError("ROI debe tener coordenadas entre 0 y 1")
    x1, y1, x2, y2 = roi
    if x2 <= x1 or y2 <= y1:
        raise ValueError("ROI inválida")
    height, width = frame.shape[:2]
    a, b, c, d = round(x1 * width), round(y1 * height), round(x2 * width), round(y2 * height)
    cropped = frame[b:d, a:c]
    if cropped.size == 0:
        raise ValueError("ROI fuera del fotograma")
    return cropped


def _fingerprint(frame):
    gray = cv2.cvtColor(cv2.resize(frame, TEMPLATE_SIZE), cv2.COLOR_BGR2GRAY)
    return cv2.equalizeHist(gray)


def _similarity(crop, template):
    current = _fingerprint(crop)
    # Normalized correlation; a flat/occluded image must never earn a match.
    if float(current.std()) < 5 or float(template.std()) < 5:
        return 0.0
    score = float(cv2.matchTemplate(current, template, cv2.TM_CCOEFF_NORMED)[0, 0])
    return max(-1.0, min(1.0, score))


def _load_templates(config, config_file):
    hives = {}
    missing = []
    for alliance in ("red", "blue"):
        spec = (config.get("hives") or {}).get(alliance) or {}
        if not spec.get("roi"):
            missing.append(f"{alliance}: ROI")
            continue
        images = {}
        for state in ("A", "B"):
            name = spec.get(f"state_{state.lower()}")
            path = (config_file.parent / name).resolve() if isinstance(name, str) and name else None
            image = cv2.imread(str(path)) if path and path.is_file() else None
            if image is None:
                missing.append(f"{alliance}: plantilla {state}")
            else:
                images[state] = _fingerprint(image)
        if len(images) == 2:
            hives[alliance] = (spec["roi"], images)
    return hives, missing


class HiveState:
    def __init__(self, stable_frames=3):
        self.stable = None
        self.candidate = None
        self.consecutive = 0
        self.stable_frames = max(2, int(stable_frames))

    def reset(self):
        self.stable = None
        self.candidate = None
        self.consecutive = 0

    def push(self, state):
        """Returns True only when two separately confirmed stable states differ."""
        if state not in {"A", "B"}:
            self.candidate = None
            self.consecutive = 0
            return False
        if state == self.candidate:
            self.consecutive += 1
        else:
            self.candidate, self.consecutive = state, 1
        if self.consecutive < self.stable_frames:
            return False
        previous = self.stable
        self.stable = state
        return previous is not None and previous != state


def _phase(second, auto_start):
    if auto_start is None:
        return None
    elapsed = second - auto_start
    if elapsed < 0:
        return "PREMATCH"
    if elapsed < 30:
        return "AUTO"
    if elapsed < 38:
        return "TRANSITION"
    if elapsed < 158:
        return "TELEOP" if elapsed < 98 else "ENDGAME"
    return "AFTER_MATCH"


def analyze_clip(clip, config_file=DEFAULT_CONFIG, sample_fps=6, progress=None):
    from backend.config import settings
    settings.require_legacy_analysis()
    clip, config_file = Path(clip), Path(config_file)
    result = {
        "status": "CALIBRATION_REQUIRED", "model": "opencv-hive-state-v1",
        "clip": clip.name, "events": [], "review_candidates": [],
        "hive_counts_observed": {"red": None, "blue": None},
        "scene_cuts": 0, "sampled_frames": 0, "missing": [],
        "note": "Conteos de transiciones visibles, NO puntuación oficial ni atribución a robot.",
    }
    if not config_file.is_file():
        result["missing"] = [str(config_file)]
        return result
    config = json.loads(config_file.read_text(encoding="utf-8"))
    hives, missing = _load_templates(config, config_file)
    result["missing"] = missing
    for side in hives:
        result["hive_counts_observed"][side] = {"AUTO": 0, "TELEOP": 0, "ENDGAME": 0, "UNKNOWN": 0}
    if not hives:
        return result
    if not (0.5 <= sample_fps <= 30):
        raise ValueError("sample_fps fuera del rango permitido")
    cap = cv2.VideoCapture(str(clip))
    if not cap.isOpened():
        raise ValueError("No se pudo abrir el video")
    states = {side: HiveState(config.get("stable_frames", 3)) for side in hives}
    threshold = float(config.get("min_similarity", 0.76))
    margin = float(config.get("min_margin", 0.12))
    if not (0.4 <= threshold <= 0.99 and 0.02 <= margin <= 0.5):
        cap.release()
        raise ValueError("Umbrales de calibración inválidos")
    auto_start = config.get("auto_start_seconds")
    if auto_start is not None:
        auto_start = float(auto_start)
    source_fps = float(cap.get(cv2.CAP_PROP_FPS))
    if source_fps <= 0 or not math.isfinite(source_fps):
        cap.release()
        raise ValueError("FPS del video desconocido")
    stride = max(1, round(source_fps / sample_fps))
    frame_total = float(cap.get(cv2.CAP_PROP_FRAME_COUNT))
    duration = round(frame_total / source_fps, 2) if math.isfinite(frame_total) and frame_total > 0 else None
    last_report_at = 0.0
    previous_thumb = None
    suppress_until = -1.0
    index = 0
    try:
        while True:
            ok, frame = cap.read()
            if not ok:
                break
            if index % stride != 0:
                index += 1
                continue
            second = index / source_fps
            index += 1
            result["sampled_frames"] += 1
            # Only decoded, visited frames contribute to the progress indicator.
            now = time.monotonic()
            if progress and (last_report_at == 0 or now - last_report_at >= 0.7):
                progress({
                    "state": "RUNNING", "second": round(second, 2), "duration": duration,
                    "sampled_frames": result["sampled_frames"], "event_count": len(result["events"]),
                })
                last_report_at = now
            thumb = cv2.cvtColor(cv2.resize(frame, (64, 36)), cv2.COLOR_BGR2GRAY)
            if previous_thumb is not None:
                difference = float(np.mean(cv2.absdiff(thumb, previous_thumb))) / 255.0
                if difference >= float(config.get("scene_cut_threshold", 0.27)):
                    result["scene_cuts"] += 1
                    suppress_until = second + 0.6
                    for tracker in states.values():
                        tracker.reset()
            previous_thumb = thumb
            if second < suppress_until:
                continue
            for side, (roi, templates) in hives.items():
                cropped = _crop(frame, roi)
                scores = {state: _similarity(cropped, template) for state, template in templates.items()}
                best = max(scores, key=scores.get)
                delta = scores[best] - scores["B" if best == "A" else "A"]
                visible = scores[best] >= threshold and delta >= margin
                if not visible:
                    states[side].push(None)
                    continue
                if states[side].push(best) and len(result["events"]) < MAX_EVENTS:
                    phase = _phase(second, auto_start)
                    event = {
                        "type": "HIVE_TIP", "alliance": side, "team_number": None,
                        "second": round(second, 2), "phase": phase,
                        "confidence": round(min(0.99, max(0.0, scores[best])), 3),
                        "status": "needs_review", "source": "opencv-calibrated",
                    }
                    result["events"].append(event)
                    category = phase if phase in {"AUTO", "TELEOP", "ENDGAME"} else "UNKNOWN"
                    result["hive_counts_observed"][side][category] += 1
                    if len(result["review_candidates"]) < MAX_CANDIDATES:
                        result["review_candidates"].append({
                            "type": "HIVE_TIP_ATTRIBUTION", "alliance": side,
                            "second": round(second, 2), "reason": "No se conoce qué robot provocó el TIP",
                        })
    finally:
        cap.release()
    if progress:
        progress({
            "state": "COMPLETED", "second": round(max(0, (index - 1) / source_fps), 2),
            "duration": duration, "sampled_frames": result["sampled_frames"],
            "event_count": len(result["events"]),
        })
    result["status"] = "NEEDS_REVIEW" if missing else "OBSERVATIONS_READY"
    result["effective_sample_fps"] = round(source_fps / stride, 2)
    return result


def calibrate(clip, *, state, alliance, second, roi, config_file=DEFAULT_CONFIG):
    if state not in {"A", "B"} or alliance not in {"red", "blue"}:
        raise ValueError("Estado debe ser A/B y alianza red/blue")
    config_file = Path(config_file)
    config = json.loads(config_file.read_text(encoding="utf-8")) if config_file.exists() else {"hives": {}}
    cap = cv2.VideoCapture(str(clip))
    if not cap.isOpened():
        raise ValueError("No se puede abrir el clip de calibración")
    try:
        cap.set(cv2.CAP_PROP_POS_MSEC, float(second) * 1000)
        ok, frame = cap.read()
        if not ok:
            raise ValueError("No hay imagen en ese segundo")
        patch = _crop(frame, roi)
    finally:
        cap.release()
    output = config_file.parent / "hive_templates" / f"{alliance}_{state}.png"
    output.parent.mkdir(parents=True, exist_ok=True)
    if not cv2.imwrite(str(output), patch):
        raise OSError("No se pudo guardar la plantilla")
    side = config.setdefault("hives", {}).setdefault(alliance, {})
    side["roi"] = roi
    side[f"state_{state.lower()}"] = str(output.relative_to(config_file.parent)).replace("\\", "/")
    config_file.write_text(json.dumps(config, ensure_ascii=False, indent=2), encoding="utf-8")
    return output


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Analizador local HIVE; requiere calibración con cámara fija")
    parser.add_argument("clip", type=Path)
    parser.add_argument("--calibrate", choices=("A", "B"))
    parser.add_argument("--alliance", choices=("red", "blue"))
    parser.add_argument("--at", type=float, default=0)
    parser.add_argument("--roi", help="x1,y1,x2,y2 normalizado entre 0 y 1")
    parser.add_argument("--config", type=Path, default=DEFAULT_CONFIG)
    args = parser.parse_args()
    if args.calibrate:
        if not args.alliance or not args.roi:
            parser.error("--calibrate requiere --alliance y --roi")
        roi = [float(v.strip()) for v in args.roi.split(",")]
        print(calibrate(args.clip, state=args.calibrate, alliance=args.alliance,
                        second=args.at, roi=roi, config_file=args.config))
    else:
        print(json.dumps(analyze_clip(args.clip, config_file=args.config), ensure_ascii=False, indent=2))
