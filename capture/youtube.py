"""Download a single public YouTube recording for the local scouting queue."""
import json
import math
import re
import shutil
import subprocess
import sys
from importlib.util import find_spec
from urllib.parse import parse_qs, urlsplit


def video_url(raw):
    url = urlsplit(raw.strip())
    if url.scheme not in {"http", "https"}:
        raise ValueError("Pega un enlace de YouTube con https://")
    if url.netloc.lower() == "youtu.be":
        video_id = url.path.removeprefix("/")
    elif url.netloc.lower() in {"youtube.com", "www.youtube.com", "m.youtube.com"}:
        video_id = (parse_qs(url.query).get("v", [""])[0] if url.path == "/watch"
                    else re.fullmatch(r"/(?:live|shorts)/([\w-]+)", url.path))
        if isinstance(video_id, re.Match):
            video_id = video_id[1]
    else:
        video_id = None
    if not video_id or not re.fullmatch(r"[A-Za-z0-9_-]{11}", video_id):
        raise ValueError("Pega un enlace a un video individual de YouTube")
    return f"https://www.youtube.com/watch?v={video_id}"


def run(command, timeout):
    try:
        return subprocess.run(command, capture_output=True, text=True, encoding="utf-8",
                              errors="replace", timeout=timeout, check=True).stdout
    except subprocess.TimeoutExpired as exc:
        raise ValueError("Se agotó el tiempo de descarga de YouTube") from exc
    except subprocess.CalledProcessError as exc:
        errors = [line.strip() for line in exc.stderr.splitlines() if "ERROR:" in line]
        raise ValueError(errors[-1][:400] if errors else "No se pudo obtener un MP4 válido") from exc


def mp4_duration(path):
    info = json.loads(run(["ffprobe", "-v", "error", "-show_entries",
                           "format=duration:stream=codec_type", "-of", "json", str(path)], 30))
    duration = float(info.get("format", {}).get("duration", 0))
    if (not math.isfinite(duration) or not 0 < duration <= 3600
            or not any(stream.get("codec_type") == "video" for stream in info.get("streams", []))):
        raise ValueError("El archivo debe contener video y durar como máximo una hora")
    return duration


def download(url, folder, start, end, max_bytes):
    executable = shutil.which("yt-dlp")
    command = [sys.executable, "-m", "yt_dlp"] if find_spec("yt_dlp") else [executable]
    if not command[0] or not shutil.which("ffmpeg") or not shutil.which("ffprobe"):
        raise ValueError("La descarga requiere yt-dlp, FFmpeg y ffprobe instalados")
    command += ["--ignore-config", "--no-playlist", "--socket-timeout", "15",
                "--retries", "1", "--extractor-retries", "1", "--js-runtimes", "node"]
    metadata = json.loads(run(command + ["--dump-single-json", "--", url], 60))
    if metadata.get("live_status") in {"is_live", "is_upcoming", "post_live"}:
        raise ValueError("El video todavía no está publicado como repetición. Usa la opción En directo.")
    duration = metadata.get("duration")
    if not isinstance(duration, (int, float)) or not math.isfinite(duration) or duration <= 0:
        raise ValueError("YouTube no informó la duración del video")
    if end is None and duration > 3600:
        raise ValueError("El video dura más de una hora. Indica el inicio y fin del partido en segundos.")
    if end is not None and end > duration:
        raise ValueError(f"El fin del recorte supera la duración del video ({duration:g} segundos)")
    options = ["--no-progress", "--max-filesize", str(max_bytes),
               "-f", "b[ext=mp4]/bv[ext=mp4]+ba[ext=m4a]", "--merge-output-format", "mp4",
               "-o", str(folder / "video.%(ext)s")]
    if end is not None:
        options += ["--download-sections", f"*{start}-{end}"]
    run(command + options + ["--", url], 1200)
    clip = folder / "video.mp4"
    if not clip.is_file() or not 0 < clip.stat().st_size <= max_bytes:
        raise ValueError("YouTube no entregó un MP4 dentro del límite de 2 GB")
    return clip, mp4_duration(clip)
