"""Local FTC computer-vision visualizer, entirely offline and cost-free.

IMPORTANT: The wireframes represent user-marked visual regions, NOT learned robot
skeletons. Movement outlines are generic scene motion, not robot detections.
No individual team scoring is generated here.
"""
from __future__ import annotations

import json
import math
from dataclasses import dataclass, field
from pathlib import Path

import cv2
import numpy as np

from capture.local_vision import DEFAULT_CONFIG, HiveState, _fingerprint, _similarity

PALETTE = [(66, 230, 170), (255, 206, 70), (190, 116, 240), (244, 144, 78)]
MAX_TRACKS = 4


def _gray(frame):
    return cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)


def _features(gray, box):
    x, y, w, h = (int(n) for n in box)
    if w < 12 or h < 12:
        return None
    mask = np.zeros_like(gray, dtype=np.uint8)
    margin = 3
    x1, y1 = max(x + margin, 0), max(y + margin, 0)
    x2, y2 = min(x + w - margin, gray.shape[1]), min(y + h - margin, gray.shape[0])
    if x2 <= x1 or y2 <= y1:
        return None
    mask[y1:y2, x1:x2] = 255
    return cv2.goodFeaturesToTrack(
        gray, maxCorners=70, qualityLevel=0.01, minDistance=5,
        blockSize=5, mask=mask,
    )


@dataclass
class TrackedRegion:
    label: str
    box: tuple[int, int, int, int]
    color: tuple[int, int, int]
    points: np.ndarray
    status: str = "TRACKING"
    confidence: float = 0.0
    trajectory: list[tuple[int, int]] = field(default_factory=list)


class ManualFeatureTracker:
    """LK optical flow for *manually* marked regions; never infers team numbers."""

    def __init__(self):
        self.tracks: list[TrackedRegion] = []
        self.previous: np.ndarray | None = None

    def reset(self):
        self.tracks.clear()
        self.previous = None

    def mark(self, frame, box, label):
        if len(self.tracks) >= MAX_TRACKS:
            raise ValueError("Máximo 4 regiones; borra marcadores para empezar de nuevo")
        x, y, w, h = map(int, box)
        height, width = frame.shape[:2]
        if x < 0 or y < 0 or w < 15 or h < 15 or x + w > width or y + h > height:
            raise ValueError("Dibuja un rectángulo mayor dentro del video")
        gray = _gray(frame)
        points = _features(gray, (x, y, w, h))
        if points is None or len(points) < 4:
            raise ValueError("Esta región no tiene puntos visuales suficientes para seguirla")
        if self.previous is None:
            self.previous = gray
        clean_label = "".join(c for c in str(label) if c.isalnum() or c in "_-")[:22]
        label = clean_label or f"Zona {len(self.tracks)+1}"
        track = TrackedRegion(
            label=label, box=(x, y, w, h),
            color=PALETTE[len(self.tracks) % len(PALETTE)],
            points=points.astype(np.float32),
        )
        track.trajectory.append((x + w // 2, y + h // 2))
        self.tracks.append(track)
        return track

    def update(self, frame, camera_cut=False):
        gray = _gray(frame)
        if self.previous is None:
            self.previous = gray
            return
        if camera_cut or self.previous.shape != gray.shape:
            for tr in self.tracks:
                tr.status = "LOST_CAMERA_CUT"
                tr.points = np.empty((0, 1, 2), dtype=np.float32)
                tr.confidence = 0
            self.previous = gray
            return
        for tr in self.tracks:
            if tr.status != "TRACKING" or len(tr.points) < 4:
                continue
            forward, ok, _ = cv2.calcOpticalFlowPyrLK(
                self.previous, gray, tr.points, None, winSize=(19, 19),
                maxLevel=2, criteria=(cv2.TERM_CRITERIA_EPS | cv2.TERM_CRITERIA_COUNT, 20, .03),
            )
            if forward is None or ok is None:
                tr.status = "LOST"
                tr.confidence = 0
                continue
            backward, reverse_ok, _ = cv2.calcOpticalFlowPyrLK(
                gray, self.previous, forward, None, winSize=(19, 19), maxLevel=2,
            )
            if backward is None or reverse_ok is None:
                tr.status = "LOST"
                tr.confidence = 0
                continue
            a = tr.points.reshape(-1, 2)
            b = forward.reshape(-1, 2)
            back = backward.reshape(-1, 2)
            valid = (ok.reshape(-1) == 1) & (reverse_ok.reshape(-1) == 1)
            valid &= np.linalg.norm(back - a, axis=1) <= 2.5
            valid &= np.isfinite(b).all(axis=1)
            if valid.sum() < 4:
                tr.status = "LOST"
                tr.confidence = 0
                continue
            delta = b[valid] - a[valid]
            median = np.median(delta, axis=0)
            spread = np.linalg.norm(delta - median, axis=1)
            inliers = spread <= max(3.0, float(np.median(spread)) * 2.8)
            if inliers.sum() < 4 or np.linalg.norm(median) > max(18, frame.shape[1] * .12):
                tr.status = "LOST"
                tr.confidence = 0
                continue
            dx, dy = np.median(delta[inliers], axis=0)
            x, y, w, h = tr.box
            nx, ny = int(round(x + dx)), int(round(y + dy))
            if nx < 0 or ny < 0 or nx + w > frame.shape[1] or ny + h > frame.shape[0]:
                tr.status = "LOST"
                tr.confidence = 0
                continue
            tr.box = (nx, ny, w, h)
            tr.points = b[valid][inliers].reshape(-1, 1, 2).astype(np.float32)
            tr.confidence = float(min(1.0, len(tr.points) / 22))
            center = (nx + w//2, ny + h//2)
            tr.trajectory.append(center)
            if len(tr.trajectory) > 64:
                tr.trajectory.pop(0)
            if len(tr.points) < 12:
                more = _features(gray, tr.box)
                if more is not None and len(more) >= 6:
                    tr.points = more.astype(np.float32)
        self.previous = gray


class LocalVisualDebugger:
    def __init__(self, config_file=DEFAULT_CONFIG):
        self.tracker = ManualFeatureTracker()
        self.config_file = Path(config_file)
        self.background = cv2.createBackgroundSubtractorMOG2(
            history=80, varThreshold=32, detectShadows=False,
        )
        self.previous_thumb = None
        self.frames = 0
        self.cuts = 0
        self.hive_counts = {"red": None, "blue": None}
        self.hives = {}
        self.hive_states = {}
        self.last_hive_state = {"red": None, "blue": None}
        self._load_hives()

    def _load_hives(self):
        if not self.config_file.is_file():
            return
        try:
            config = json.loads(self.config_file.read_text(encoding="utf-8"))
            for side in ("red", "blue"):
                cfg = (config.get("hives") or {}).get(side) or {}
                roi = cfg.get("roi")
                if not isinstance(roi, list) or len(roi) != 4 or not all(
                    type(v) in (int, float) and math.isfinite(v) and 0 <= v <= 1 for v in roi
                ):
                    continue
                templates = {}
                for state in ("A", "B"):
                    filename = cfg.get("state_" + state.lower())
                    if not filename:
                        continue
                    path = (self.config_file.parent / filename).resolve()
                    # Never follow absolute paths or paths outside calibration folder.
                    if not path.is_relative_to(self.config_file.parent.resolve()):
                        continue
                    image = cv2.imread(str(path)) if path.is_file() else None
                    if image is not None:
                        templates[state] = _fingerprint(image)
                if len(templates) == 2:
                    self.hives[side] = (roi, templates)
                    self.hive_states[side] = HiveState(cfg.get("stable_frames", 3))
                    self.hive_counts[side] = 0
            self.similarity = float(config.get("min_similarity", 0.76))
            self.margin = float(config.get("min_margin", 0.12))
        except (OSError, ValueError, TypeError, KeyError):
            self.hives.clear()
            self.hive_states.clear()
            self.hive_counts = {"red": None, "blue": None}

    def reset(self):
        self.__init__(self.config_file)

    def mark(self, frame, box, label):
        return self.tracker.mark(frame, box, label)

    def process(self, frame, motion=True, keypoints=True):
        """Returns annotated BGR frame and truthful diagnostic counters."""
        self.frames += 1
        h, w = frame.shape[:2]
        thumbnail = cv2.cvtColor(cv2.resize(frame, (64, 36)), cv2.COLOR_BGR2GRAY)
        cut = False
        if self.previous_thumb is not None:
            diff = float(np.mean(cv2.absdiff(thumbnail, self.previous_thumb))) / 255.0
            if diff > 0.27:
                cut = True
                self.cuts += 1
        self.previous_thumb = thumbnail
        self.tracker.update(frame, camera_cut=cut)
        canvas = frame.copy()

        generic_blobs = 0
        if motion:
            mask = self.background.apply(frame, learningRate=0.2 if cut else -1)
            mask = cv2.medianBlur(mask, 5)
            contours, _ = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
            candidates = sorted(contours, key=cv2.contourArea, reverse=True)[:20]
            for contour in candidates:
                x, y, cw, ch = cv2.boundingRect(contour)
                area = cw * ch
                if area < w * h * .0018 or area > w * h * .2:
                    continue
                generic_blobs += 1
                cv2.rectangle(canvas, (x, y), (x+cw, y+ch), (0, 175, 255), 1)
                cv2.putText(canvas, "MOVIMIENTO", (x, max(15, y-5)),
                            cv2.FONT_HERSHEY_SIMPLEX, .4, (0, 175, 255), 1)
        else:
            self.background.apply(frame)

        for side, (roi, templates) in self.hives.items():
            xa, ya, xb, yb = roi
            x1, y1, x2, y2 = [int(n) for n in (xa*w, ya*h, xb*w, yb*h)]
            crop = frame[y1:y2, x1:x2]
            color = (80, 80, 255) if side == "red" else (255, 180, 70)
            cv2.rectangle(canvas, (x1, y1), (x2, y2), color, 2)
            if crop.size and not cut:
                scores = {k: _similarity(crop, v) for k, v in templates.items()}
                best = max(scores, key=scores.get)
                other = "B" if best == "A" else "A"
                state = best if scores[best] >= self.similarity and scores[best] - scores[other] >= self.margin else None
                if self.hive_states[side].push(state):
                    self.hive_counts[side] += 1
                self.last_hive_state[side] = self.hive_states[side].stable
            elif cut:
                self.hive_states[side].reset()
                self.last_hive_state[side] = None
            text = f"HIVE {side.upper()} {self.last_hive_state[side] or '?'} | TIPs vistos {self.hive_counts[side]}"
            cv2.putText(canvas, text, (x1, max(18, y1-7)),
                        cv2.FONT_HERSHEY_SIMPLEX, .48, color, 2)

        for tr in self.tracker.tracks:
            x, y, bw, bh = tr.box
            c = tr.color if tr.status == "TRACKING" else (110, 110, 110)
            cv2.rectangle(canvas, (x, y), (x+bw, y+bh), c, 2)
            # Diagnostic wireframe: centroid and corners, NOT trained pose estimation.
            center = (x+bw//2, y+bh//2)
            for corner in ((x,y),(x+bw,y),(x+bw,y+bh),(x,y+bh)):
                cv2.line(canvas, center, corner, c, 1)
            cv2.circle(canvas, center, 4, c, -1)
            if keypoints and tr.status == "TRACKING":
                for point in tr.points.reshape(-1, 2):
                    cv2.circle(canvas, tuple(np.rint(point).astype(int)), 2, (255, 255, 255), -1)
                for start, end in zip(tr.trajectory, tr.trajectory[1:]):
                    cv2.line(canvas, start, end, c, 2)
            cv2.putText(canvas, f"{tr.label} | {tr.status}",
                        (x, max(17, y-9)), cv2.FONT_HERSHEY_SIMPLEX, .53, c, 2)
        if cut:
            cv2.putText(canvas, "CORTE DE CAMARA: TRACKS SUSPENDIDOS",
                        (14, 55), cv2.FONT_HERSHEY_SIMPLEX, .6, (0, 0, 255), 2)
        cv2.rectangle(canvas, (0, 0), (w, 28), (10, 12, 17), -1)
        cv2.putText(canvas, "LOCAL CV | zonas manuales / HIVE calibrado | sin scoring oficial",
                    (10, 19), cv2.FONT_HERSHEY_SIMPLEX, .5, (240, 225, 200), 1)
        stats = {
            "frames": self.frames, "scene_cuts": self.cuts,
            "manual_regions": len(self.tracker.tracks),
            "regions_tracking": sum(t.status == "TRACKING" for t in self.tracker.tracks),
            "generic_motion_candidates": generic_blobs,
            "hive_counts": dict(self.hive_counts),
            "hive_states": dict(self.last_hive_state),
        }
        return canvas, stats
