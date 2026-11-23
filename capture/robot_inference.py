"""Optional local robot detector using validated YOLO26 ONNX (NCHW, N,6).

No model is auto-downloaded. Only a *custom* ONNX model with an explicit
robot class can return robot detections. Generic COCO weights do NOT count.
"""
from __future__ import annotations

import json
import math
import os
import time
from pathlib import Path

import cv2
import numpy as np
from backend.config import ROOT

DEFAULT_MODEL = ROOT / "models" / "ftc_robot.onnx"
DEFAULT_LABELS = ROOT / "models" / "ftc_robot.names.json"


class ModelUnavailable(RuntimeError):
    pass


def _labels(path: Path) -> dict[int, str]:
    data = json.loads(path.read_text(encoding="utf-8"))
    if isinstance(data, list):
        return {i: str(v).lower() for i, v in enumerate(data)}
    if isinstance(data, dict):
        return {int(k): str(v).lower() for k, v in data.items()}
    raise ModelUnavailable("Etiquetas del modelo inválidas")


def _letterbox(image, target=640):
    h, w = image.shape[:2]
    ratio = min(target / w, target / h)
    nw, nh = max(1, round(w * ratio)), max(1, round(h * ratio))
    scaled = cv2.resize(image, (nw, nh), interpolation=cv2.INTER_LINEAR)
    left, top = (target - nw)//2, (target - nh)//2
    padded = np.full((target, target, 3), 114, dtype=np.uint8)
    padded[top:top+nh, left:left+nw] = scaled
    nchw = np.ascontiguousarray(
        cv2.cvtColor(padded, cv2.COLOR_BGR2RGB).transpose(2, 0, 1)[None],
        dtype=np.float32,
    ) / 255.0
    return nchw, ratio, left, top


def decode_yolo26(result, *, names, ratio, left, top, shape,
                  conf=0.38, max_robots=8):
    """Accept end-to-end YOLO26 ONNX output (1,300,6) x1,y1,x2,y2,p,class.

    Fail closed on any other output shape; interpreting a legacy YOLO head
    as this format would silently produce invalid detections.
    """
    array = np.asarray(result)
    if array.ndim == 3 and array.shape[0] == 1:
        array = array[0]
    if array.ndim != 2 or array.shape[1] != 6:
        raise ModelUnavailable("Se requiere ONNX YOLO26 con salida (N,6)")
    h, w = shape[:2]
    boxes, confidences, classes = [], [], []
    for row in array:
        if not np.isfinite(row).all():
            continue
        x1, y1, x2, y2, score, cls = (float(v) for v in row)
        cls_id = int(round(cls))
        if score < conf or abs(cls-cls_id) > 0.01 or names.get(cls_id) not in ("robot", "ftc_robot"):
            continue
        if x2 <= x1 or y2 <= y1:
            continue
        a = max(0, min(w-1, int(round((x1-left)/ratio))))
        b = max(0, min(h-1, int(round((y1-top)/ratio))))
        c = max(0, min(w, int(round((x2-left)/ratio))))
        d = max(0, min(h, int(round((y2-top)/ratio))))
        if c-a < 8 or d-b < 8:
            continue
        boxes.append([a, b, c-a, d-b])
        confidences.append(score)
        classes.append(cls_id)
    if not boxes:
        return []
    keep = cv2.dnn.NMSBoxes(boxes, confidences, conf, 0.45)
    if keep is None or not len(keep):
        return []
    return [
        {"box": boxes[int(i)], "confidence": round(float(confidences[int(i)]),3),
         "class": names[classes[int(i)]]}
        for i in np.asarray(keep).reshape(-1)[:max_robots]
    ]


class RobotONNXDetector:
    def __init__(self, model=DEFAULT_MODEL, labels=DEFAULT_LABELS, conf=0.38):
        self.model = Path(model)
        self.labels_path = Path(labels)
        self.conf = conf
        self.ready = False
        self.reason = "Falta modelo custom entrenado; contornos = movimiento sin identidad"
        self.provider = None
        self.session = None
        self.input_name = None
        self.size = 640
        if not self.model.is_file():
            return
        if not self.labels_path.is_file():
            self.reason = "Falta archivo ftc_robot.names.json validado"
            return
        try:
            self.names = _labels(self.labels_path)
            if not any(v in ("robot", "ftc_robot") for v in self.names.values()):
                raise ModelUnavailable("Modelo sin clase 'robot': no se admitirán predicciones")
            import onnxruntime as ort
            available = ort.get_available_providers()
            dml = "DmlExecutionProvider" in available and os.name == "nt"
            providers = ["DmlExecutionProvider", "CPUExecutionProvider"] if dml else ["CPUExecutionProvider"]
            options = ort.SessionOptions()
            options.enable_mem_pattern = not dml
            if dml:
                options.execution_mode = ort.ExecutionMode.ORT_SEQUENTIAL
            self.session = ort.InferenceSession(
                str(self.model), sess_options=options, providers=providers,
            )
            if dml and "DmlExecutionProvider" not in self.session.get_providers():
                raise ModelUnavailable("DirectML no pudo inicializarse")
            inputs = self.session.get_inputs()
            if len(inputs) != 1 or len(inputs[0].shape) != 4 or inputs[0].shape[1] != 3:
                raise ModelUnavailable("Modelo ONNX sin entrada [1,3,H,W]")
            input_size = inputs[0].shape[2:]
            if input_size[0] != input_size[1] or not isinstance(input_size[0], int):
                raise ModelUnavailable("Exporta el modelo con resolución cuadrada estática")
            self.size = input_size[0]
            outputs = self.session.get_outputs()
            if len(outputs) != 1:
                raise ModelUnavailable("Exporta el detector YOLO26 con una sola salida")
            self.input_name = inputs[0].name
            self.provider = "DirectML" if dml else "CPU"
            self.ready = True
            self.reason = ""
        except (ImportError, OSError, ValueError, ModelUnavailable) as exc:
            self.session = None
            self.reason = str(exc)[:180]

    def detect(self, image):
        if not self.ready:
            return []
        chw, ratio, left, top = _letterbox(image, self.size)
        output = self.session.run(None, {self.input_name: chw})[0]
        return decode_yolo26(output, names=self.names, ratio=ratio,
                             left=left, top=top, shape=image.shape, conf=self.conf)


class CentroidTracker:
    """Track anonymous robot detections between frames, without asserting teams."""
    def __init__(self, ttl=5):
        self.next_id = 1
        self.tracks = {}
        self.ttl = ttl

    def reset(self):
        self.tracks.clear()

    def update(self, detected, width, height):
        previous = dict(self.tracks)
        matched = set()
        result = []
        for obj in sorted(detected, key=lambda d: -d["confidence"]):
            x,y,w,h = obj["box"]
            center = (x+w/2, y+h/2)
            best, min_distance = None, float("inf")
            for idx, track in previous.items():
                if idx in matched or track["miss"] >= self.ttl:
                    continue
                dx = center[0]-track["center"][0]
                dy = center[1]-track["center"][1]
                dist = math.hypot(dx,dy)
                if dist < min_distance and dist < max(width,height)*0.13:
                    best, min_distance = idx, dist
            if best is None:
                best = self.next_id
                self.next_id += 1
            self.tracks[best] = {
                "center": center,
                "miss": 0,
                "history": (previous.get(best, {}).get("history", []) + [center])[-32:],
            }
            matched.add(best)
            result.append({**obj, "track_id": best, "team_number": None,
                           "trajectory": self.tracks[best]["history"]})
        for idx, track in previous.items():
            if idx not in matched:
                self.tracks[idx]["miss"] = track["miss"]+1
                if self.tracks[idx]["miss"] >= self.ttl:
                    del self.tracks[idx]
        return result


def paint_robots(frame, detections):
    result = frame.copy()
    for row in detections:
        x,y,w,h = row["box"]
        cv2.rectangle(result, (x,y), (x+w,y+h), (45,230,110),2)
        path = row.get("trajectory", [])
        for a,b in zip(path,path[1:]):
            cv2.line(result,tuple(map(int,a)),tuple(map(int,b)),(60,200,250),2)
        cv2.putText(result, f"ROBOT TRACK {row['track_id']} | {row['confidence']:.2f}",
                    (x,max(y-8,12)),cv2.FONT_HERSHEY_SIMPLEX,0.48,(45,230,110),2)
    return result
