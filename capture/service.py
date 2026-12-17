import shutil
import subprocess
import threading
from tempfile import TemporaryDirectory
from collections import deque
from pathlib import Path
from datetime import datetime
from backend.config import ROOT, settings
from capture.signal_scout import PROFILE, SignalScout, monitor, segment_command

class CaptureService:
    def __init__(self):
        self.process: subprocess.Popen | None = None
        self.ffmpeg: subprocess.Popen | None = None
        self.url: str | None = None
        self.output: Path | None = None
        self.started_at: datetime | None = None
        self.logs = deque(maxlen=100)
        self.detector_thread = None
        self.preview = None
        self.signal_mode = False
        self.detector = None
        self.stop_requested = threading.Event()
        self.reconnecting = False
        self.capture_seconds = None

    def log(self, message: str):
        self.logs.append({"time": datetime.now().isoformat(timespec="seconds"), "message": message})

    def display_path(self, path: Path | None):
        if not path: return None
        try: return str(path.relative_to(ROOT))
        except ValueError: return str(path)

    def start(self, url: str, name: str = "live", signal_mode: bool = False, event=None) -> dict:
        if not shutil.which("streamlink"): raise RuntimeError("Streamlink no está instalado")
        if not shutil.which("ffmpeg"): raise RuntimeError("FFmpeg no está instalado; instala FFmpeg antes de capturar")
        if ((self.ffmpeg and self.ffmpeg.poll() is None)
                or (self.detector_thread and self.detector_thread.is_alive())):
            raise RuntimeError("Ya hay una captura activa; detenla antes de iniciar otra")
        if signal_mode and not PROFILE.is_file():
            raise RuntimeError("Falta calibrar la trompeta y el marcador")
        detector = SignalScout() if signal_mode else None
        self.detector = detector
        source_name = name.strip()[:80]
        name = "".join(ch for ch in name if ch.isalnum() or ch in "-_")[:60] or "live"
        output = ROOT / settings.recordings_dir / f"{name}_{datetime.now():%Y%m%d_%H%M%S}.ts"
        self.signal_mode = signal_mode
        self.preview = None
        scratch = TemporaryDirectory(prefix="scout-live-") if signal_mode else None
        self.stop_requested.clear()
        self.process, self.ffmpeg = self._start_pipeline(url, Path(scratch.name) if scratch else None, output)
        self.url, self.output = url, None if signal_mode else output
        self.started_at = datetime.now()
        self.log(f"Captura iniciada: {url}")
        if signal_mode:
            def work():
                try:
                    while not self.stop_requested.is_set():
                        self.reconnecting = False
                        monitor(self.ffmpeg, Path(scratch.name), detector, url, self.log,
                                on_clip=lambda clip: setattr(self, "output", clip),
                                on_preview=lambda frame: setattr(self, "preview", frame), event=event,
                                source_name=source_name)
                        if self.stop_requested.is_set():
                            break
                        self.reconnecting = True
                        self.log("La señal se interrumpió. Conservando el partido y reconectando…")
                        self._terminate_pipeline()
                        if self.stop_requested.wait(3):
                            break
                        self.process, self.ffmpeg = self._start_pipeline(url, Path(scratch.name), None)
                        self.log("Conexión del directo restablecida; continúa la captura.")
                except Exception as exc:
                    self.log(f"Detector detenido: {exc}")
                finally:
                    self.reconnecting = False
                    self._terminate_pipeline()
                    self.preview = None
                    scratch.cleanup()
            self.log("Escuchando trompeta y buscando resultados en este equipo.")
            self.detector_thread = threading.Thread(target=work, daemon=True)
            self.detector_thread.start()
        else:
            self.log(f"Guardando vídeo en {self.display_path(output)}")
        return {"url": url, "output": self.display_path(self.output), "pid": self.ffmpeg.pid,
                "status": "LISTENING" if signal_mode else "RECORDING"}

    def stop(self) -> dict:
        self.stop_requested.set()
        self._terminate_pipeline()
        self.log("Captura detenida por el usuario")
        return {"status": "STOPPED", "url": self.url, "output": self.display_path(self.output)}

    def status(self) -> dict:
        active = bool(self.ffmpeg and self.ffmpeg.poll() is None)
        size = self.output.stat().st_size if self.output and self.output.exists() else 0
        status = ("LISTENING" if self.signal_mode else "RECORDING") if active else "IDLE"
        if self.signal_mode and self.reconnecting:
            status = "RECONNECTING"
        if active and self.detector and self.detector.playing_since is not None:
            status = "IN_MATCH"
        return {"active": active, "status": status, "url": self.url, "output": self.display_path(self.output), "bytes": size, "started_at": self.started_at.isoformat() if self.started_at else None, "logs": list(self.logs), "preview_ready": bool(self.preview or size), "capture_seconds": self.capture_seconds, "elapsed_seconds": (datetime.now()-self.started_at).total_seconds() if self.started_at else None, "disk_free_bytes": shutil.disk_usage(ROOT).free}

    def _start_pipeline(self, url: str, scratch: Path | None, output: Path | None):
        stream = subprocess.Popen(
            ["streamlink", "--retry-streams", "30", "--retry-max", "10",
             "--stream-segment-attempts", "10", "--stream-segment-threads", "3",
             "--stream-segment-timeout", "20", "--stream-timeout", "120",
             "--hls-playlist-reload-attempts", "10", "--hls-live-edge", "5",
             "--stdout", url, "best"], stdout=subprocess.PIPE,
        )
        try:
            command = segment_command("pipe:0") if scratch else ["ffmpeg", "-nostdin", "-i", "pipe:0", "-c", "copy", str(output)]
            command[1:1] = ["-progress", "pipe:1", "-nostats"]
            ffmpeg = subprocess.Popen(command, stdin=stream.stdout, stdout=subprocess.PIPE,
                                     text=True, encoding="utf-8", cwd=str(scratch) if scratch else None)
            self.capture_seconds = None
            def progress_reader():
                for line in ffmpeg.stdout:
                    key, _, value = line.strip().partition("=")
                    if key == "out_time_us":
                        try: self.capture_seconds = int(value) / 1_000_000
                        except ValueError: pass
                ffmpeg.stdout.close()
            threading.Thread(target=progress_reader, daemon=True, name="ffmpeg-progress").start()
        except OSError:
            stream.terminate()
            stream.wait(timeout=5)
            raise
        finally:
            stream.stdout.close()
        return stream, ffmpeg

    def _terminate_pipeline(self):
        for process in (self.process, self.ffmpeg):
            if process and process.poll() is None:
                process.terminate()
        for process in (self.process, self.ffmpeg):
            if process and process.poll() is None:
                try:
                    process.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    process.kill()
        self.process = None
        self.ffmpeg = None

capture_service = CaptureService()
