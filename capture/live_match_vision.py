"""Nonblocking live CV worker fed by already-completed 2s FFmpeg segments.

It never waits for the end of the match. Queue of ONE keeps the output near
the live edge even if inference is slower than incoming video. No LLM calls.
"""
from __future__ import annotations
import math
import queue
import threading
import time
from pathlib import Path

import cv2
import numpy as np

from capture.robot_inference import (
    RobotONNXDetector, CentroidTracker, paint_robots,
)

SAMPLE_FPS = 4
PREVIEW_WIDTH = 840


class LiveMatchVision:
    def __init__(self, detector=None):
        self.detector = detector or RobotONNXDetector()
        self.tracker = CentroidTracker()
        self.queue = queue.Queue(maxsize=1)
        self.lock = threading.Lock()
        self.stop_event = threading.Event()
        self.thread = None
        self.background = cv2.createBackgroundSubtractorMOG2(
            history=65, varThreshold=30, detectShadows=False)
        self.previous_thumb = None
        self.horn = None
        self.state = self._initial()
        self.jpeg = None

    def _initial(self):
        return {
            "active": False, "status": "WAITING_FOR_MATCH",
            "detector": "YOLO26_ONNX" if self.detector.ready else "MOTION_ONLY",
            "provider": self.detector.provider,
            "model_ready": self.detector.ready,
            "model_reason": self.detector.reason,
            "fps_target": SAMPLE_FPS, "frames_processed": 0,
            "video_second": None, "match_second": None,
            "latency_ms": None, "detections": [],
            "robots_visible": None, "scene_cuts": 0, "dropped_segments": 0,
            "latest_sample_time": None,
            "note": "Tracks anónimos, sin números de equipo ni puntos oficiales.",
        }

    def start(self):
        if self.thread and self.thread.is_alive():
            return
        self.stop_event.clear()
        self.thread = threading.Thread(target=self._run, daemon=True, name="ftc-live-vision")
        self.thread.start()

    def reset_match(self, horn):
        with self.lock:
            self.horn = float(horn)
            self.tracker.reset()
            self.background = cv2.createBackgroundSubtractorMOG2(
                history=65, varThreshold=30, detectShadows=False)
            self.previous_thumb = None
            self.state = self._initial()
            self.state.update(active=True, status="PROCESSING_MATCH")
            self.jpeg = None
            while not self.queue.empty():
                try: self.queue.get_nowait()
                except queue.Empty: break

    def submit(self, segment, start_second, end_second, horn):
        if horn is None:
            return
        if self.horn is None or abs(self.horn-horn)>0.25:
            self.reset_match(horn)
        self.start()
        entry = (Path(segment), float(start_second), float(end_second), float(horn))
        try:
            self.queue.put_nowait(entry)
        except queue.Full:
            try: self.queue.get_nowait()
            except queue.Empty: pass
            with self.lock:
                self.state["dropped_segments"] += 1
            try: self.queue.put_nowait(entry)
            except queue.Full: pass

    def _motion(self, frame, camera_cut):
        mask = self.background.apply(frame, learningRate=0.25 if camera_cut else -1)
        mask = cv2.medianBlur(mask, 5)
        contours,_ = cv2.findContours(mask,cv2.RETR_EXTERNAL,cv2.CHAIN_APPROX_SIMPLE)
        result = frame.copy()
        h,w = frame.shape[:2]
        count=0
        for contour in sorted(contours,key=cv2.contourArea,reverse=True)[:15]:
            x,y,bw,bh = cv2.boundingRect(contour)
            if not h*w*.0015 < bw*bh < h*w*.13:
                continue
            cv2.rectangle(result,(x,y),(x+bw,y+bh),(0,176,255),1)
            count+=1
        return result, count

    def _handle(self, path, segment_start, end, horn):
        cap=cv2.VideoCapture(str(path))
        if not cap.isOpened():
            return
        fps=float(cap.get(cv2.CAP_PROP_FPS))
        if not math.isfinite(fps) or fps <= 0:
            cap.release()
            return
        stride=max(1,round(fps/SAMPLE_FPS))
        idx=0
        try:
            while not self.stop_event.is_set():
                ok, frame=cap.read()
                if not ok:
                    break
                if idx % stride != 0:
                    idx+=1
                    continue
                video_second=segment_start+idx/fps
                idx+=1
                if video_second < horn:
                    continue
                # Analyze in 960px width max. Small inference keeps 8GB GPU useful.
                h,w=frame.shape[:2]
                if w>PREVIEW_WIDTH:
                    frame=cv2.resize(frame,(PREVIEW_WIDTH,round(h*PREVIEW_WIDTH/w)))
                thumb=cv2.cvtColor(cv2.resize(frame,(64,36)),cv2.COLOR_BGR2GRAY)
                camera_cut=False
                if self.previous_thumb is not None:
                    camera_cut=float(np.mean(cv2.absdiff(thumb,self.previous_thumb)))/255.0 >.27
                self.previous_thumb=thumb
                if camera_cut:
                    self.tracker.reset()
                started=time.perf_counter()
                with self.lock:
                    if self.horn != horn:
                        break
                if self.detector.ready and not camera_cut:
                    try:
                        detected=self.detector.detect(frame)
                        observations=self.tracker.update(detected,frame.shape[1],frame.shape[0])
                        annotated=paint_robots(frame,observations)
                        visible=len(observations)
                        if not observations:
                            cv2.putText(annotated,"NINGUN ROBOT DETECTADO (NO EQUIVALE A CERO)",
                                        (12,50),cv2.FONT_HERSHEY_SIMPLEX,.48,(0,220,255),1)
                    except Exception as exc:
                        # Disarm invalid weights instead of repeatedly blocking a 12h stream.
                        self.detector.ready=False
                        self.detector.reason=str(exc)[:150]
                        annotated, _=self._motion(frame,camera_cut)
                        observations=[]
                        visible=None
                else:
                    annotated, _=self._motion(frame,camera_cut)
                    observations=[]
                    visible=None
                line = "ROBOTS DETECTADOS (NO EQUIPOS)" if self.detector.ready else "SOLO MOVIMIENTO (SIN MODELO ENTRENADO)"
                cv2.rectangle(annotated,(0,0),(annotated.shape[1],28),(12,12,15),-1)
                cv2.putText(annotated,line,(10,18),cv2.FONT_HERSHEY_SIMPLEX,.48,(255,238,216),1)
                if camera_cut:
                    cv2.putText(annotated,"CORTE: TRACKING REINICIADO",
                                (10,55),cv2.FONT_HERSHEY_SIMPLEX,.5,(0,0,255),2)
                ok,encoded=cv2.imencode(".jpg",annotated,[int(cv2.IMWRITE_JPEG_QUALITY),74])
                duration_ms=round((time.perf_counter()-started)*1000,1)
                with self.lock:
                    if self.horn != horn: break
                    self.state.update(
                        active=True, status="PROCESSING_MATCH",
                        detector="YOLO26_ONNX" if self.detector.ready else "MOTION_ONLY",
                        model_ready=self.detector.ready,
                        model_reason=self.detector.reason,
                        frames_processed=self.state["frames_processed"]+1,
                        video_second=round(video_second,2),
                        match_second=round(video_second-horn,2),
                        latency_ms=duration_ms,
                        robots_visible=visible,
                        detections=[
                            {k:row[k] for k in ("track_id","team_number","box","confidence")}
                            for row in observations
                        ],
                        scene_cuts=self.state["scene_cuts"]+int(camera_cut),
                        latest_sample_time=time.time(),
                    )
                    if ok:
                        self.jpeg=encoded.tobytes()
        finally:
            cap.release()

    def _run(self):
        while not self.stop_event.is_set():
            try:
                item=self.queue.get(timeout=.25)
            except queue.Empty:
                continue
            try:
                self._handle(*item)
            except (cv2.error, ValueError, OSError) as exc:
                with self.lock:
                    self.state["status"]="ERROR"
                    self.state["model_reason"]=str(exc)[:160]

    def finish(self):
        # Invalidate any in-flight frame work from the finishing match.
        with self.lock:
            result=self._safe_snapshot()
            result["active"]=False
            result["status"]="MATCH_FINISHED"
            self.horn=None
            self.state["active"]=False
            self.state["status"]="MATCH_FINISHED"
            while not self.queue.empty():
                try: self.queue.get_nowait()
                except queue.Empty: break
        return result

    def _safe_snapshot(self):
        return {k: (list(v) if k=="detections" else v)
                for k,v in self.state.items()}

    def snapshot(self):
        with self.lock:
            return self._safe_snapshot()

    def frame(self):
        with self.lock:
            return self.jpeg

    def stop(self):
        self.stop_event.set()
        if self.thread and self.thread.is_alive():
            self.thread.join(timeout=3)
        with self.lock:
            self.state["active"]=False
            if self.state["status"]=="PROCESSING_MATCH":
                self.state["status"]="STOPPED"
