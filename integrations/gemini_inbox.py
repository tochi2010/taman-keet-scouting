"""Collect completed Gemini JSON downloads from a dedicated local folder."""

import logging
import threading
import time
from pathlib import Path

from backend.config import settings
from integrations.drive_bridge import ID, MAX_RESULT_BYTES

LOGGER = logging.getLogger(__name__)
POLL_SECONDS = 3
SCAN_LOCK = threading.Lock()
stop_event = threading.Event()
worker = None


def inbox_folder():
    value = settings.gemini_manual_inbox
    if not settings.gemini_web_local or not value:
        return None
    path = Path(value).expanduser()
    return path.resolve() if path.is_absolute() and path.is_dir() else None


def archive_file(source, directory, root):
    if not directory.resolve().is_relative_to(root):
        raise OSError("La carpeta de destino sale de la bandeja de Scouting")
    directory.mkdir(parents=True, exist_ok=True)
    destination = directory / source.name
    number = 2
    while destination.exists():
        destination = directory / f"{source.stem}-{number}{source.suffix}"
        number += 1
    source.rename(destination)
    return destination


def scan(import_result):
    counts = {"enabled": False, "organized": 0, "validated": 0, "reviewFiles": 0, "pending": 0}
    folder = inbox_folder()
    if folder is None:
        return counts
    counts["enabled"] = True
    with SCAN_LOCK:
        for source in sorted(folder.iterdir()):
            if source.suffix.lower() != ".json" or source.is_symlink() or not source.is_file():
                continue
            try:
                before = source.stat()
                if time.time() - before.st_mtime < POLL_SECONDS:
                    counts["pending"] += 1
                    continue
                with source.open("rb") as stream:
                    body = stream.read(MAX_RESULT_BYTES + 1)
                after = source.stat()
                if (before.st_size, before.st_mtime_ns) != (after.st_size, after.st_mtime_ns):
                    counts["pending"] += 1
                    continue
                result = None
                error = None
                try:
                    result = import_result(body)
                    if result["state"] == "INVALID":
                        error = result.get("error") or "El resultado no pasó la validación"
                    elif not ID.fullmatch(result["id"]):
                        error = "El partido devuelto no tiene un identificador válido"
                except ValueError as exc:
                    error = str(exc)
                latest = source.stat()
                if (latest.st_size, latest.st_mtime_ns) != (after.st_size, after.st_mtime_ns):
                    counts["pending"] += 1
                    continue
                if error is not None:
                    destination = archive_file(source, folder / "Por revisar", folder)
                    destination.with_suffix(destination.suffix + ".error.txt").write_text(error + "\n", encoding="utf-8")
                    continue
                archive_file(source, folder / "Por partido" / result["id"], folder)
                counts["organized"] += 1
                counts["validated"] += result["state"] == "VALIDATED"
            except OSError as exc:
                counts["pending"] += 1
                LOGGER.warning("No se pudo organizar %s: %s", source.name, exc)
        review_folder = folder / "Por revisar"
        if review_folder.resolve().is_relative_to(folder):
            counts["reviewFiles"] = sum(path.is_file() for path in review_folder.glob("*.json"))
    return counts


def start_worker(import_result):
    global worker
    if worker and worker.is_alive():
        return
    stop_event.clear()

    def run():
        while not stop_event.is_set():
            try:
                scan(import_result)
            except OSError:
                LOGGER.exception("No se pudo leer la bandeja de Scouting")
            stop_event.wait(POLL_SECONDS)

    worker = threading.Thread(target=run, name="scouting-gemini-inbox", daemon=True)
    worker.start()


def stop_worker():
    stop_event.set()
