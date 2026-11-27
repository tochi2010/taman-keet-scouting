"""Ventana local para preparar partidos y entregar el JSON de Gemini Web."""

import json
import os
import shutil
import sqlite3
import tkinter as tk
import webbrowser
from collections import Counter
from datetime import datetime
from pathlib import Path
from tempfile import NamedTemporaryFile
from threading import Thread
from tkinter import filedialog, messagebox, ttk
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from backend.config import ROOT, settings
from capture.source import source_url
from integrations.manual_gemini import (
    assemble_team_parts, completed_clips, mark_sent, number_clips,
    numbered_video as create_numbered_video, saved_team_parts,
)
from integrations import web_queue_local
from integrations.drive_bridge import MAX_RESULT_BYTES, read_json

RECORDINGS = (ROOT / settings.recordings_dir).resolve()
NUMBERED = RECORDINGS / "partidos-numerados"
DOWNLOADS = Path.home() / "Downloads"
RECORDINGS_REFRESH_MS = 750
STATUS_LABELS = {
    "READY": "Listo para Gemini", "QUEUED": "Preparando prompt",
    "WAITING": "En Gemini", "AWAITING_USER": "En Gemini", "AGENT_WORKING": "En Gemini",
    "RECEIVED": "Validando JSON", "VALIDATED": "Validado",
    "INVALID": "JSON requiere corrección", "EXPIRED": "Tiempo agotado",
}


def saved_clips():
    return completed_clips(RECORDINGS)


def file_version(path):
    try:
        stat = path.stat()
        return stat.st_mtime_ns, stat.st_size
    except OSError:
        return None


def numbered_video(clip, number):
    return create_numbered_video(clip, number, NUMBERED)


def report_for(clip):
    try:
        report = read_json(clip.with_suffix(".json"))
        return report if isinstance(report, dict) else {}
    except (OSError, ValueError):
        return {}


def copy_video(source, destination):
    temp = None
    try:
        with NamedTemporaryFile(dir=destination.parent, suffix=".copia", delete=False) as handle:
            temp = Path(handle.name)
            with source.open("rb") as video:
                shutil.copyfileobj(video, handle)
        temp.replace(destination)
    finally:
        if temp:
            temp.unlink(missing_ok=True)


class ManualScouting:
    def __init__(self, root):
        self.root = root
        self.clips = {}
        self.numbers = {}
        self.states = {}
        self.next_id = None
        self.recordings_version = None
        self.prompt = ""
        self.busy = False
        self.status = tk.StringVar()
        self.progress = tk.StringVar()
        root.title("Tamán Keet · Partidos para Gemini Web")
        root.geometry("1020x690")
        root.minsize(760, 510)
        frame = ttk.Frame(root, padding=14)
        frame.pack(fill="both", expand=True)
        ttk.Label(frame, text="MP4 guardados en esta computadora", font=("Segoe UI", 14, "bold")).pack(anchor="w")
        ttk.Label(frame, text=str(NUMBERED), wraplength=900).pack(anchor="w", pady=(2, 3))
        ttk.Label(frame, textvariable=self.progress).pack(anchor="w", pady=(0, 7))
        self.table = ttk.Treeview(frame, columns=("source", "saved", "size", "state"), height=8, selectmode="browse")
        for column, title, width in (
            ("#0", "MP4 / partido oficial", 220), ("source", "Directo de origen", 150),
            ("saved", "Guardado", 100), ("size", "Tamaño", 75), ("state", "Estado", 225),
        ):
            self.table.heading(column, text=title)
            self.table.column(column, width=width)
        self.table.pack(fill="x")
        self.table.bind("<<TreeviewSelect>>", lambda _: self.show_prompt())

        controls = ttk.Frame(frame)
        controls.pack(fill="x", pady=9)
        for label, action in (
            ("Carpeta numerada", self.open_folder),
            ("Copiar ruta del MP4", self.copy_path),
            ("Guardar copia del MP4…", self.save_copy),
            ("Abrir directo original", self.open_source),
            ("Abrir Gemini Web", lambda: webbrowser.open(web_queue_local.open_gemini_web_url())),
        ):
            ttk.Button(controls, text=label, command=action).pack(side="left", padx=(0, 6))

        results = ttk.Frame(frame)
        results.pack(fill="x", pady=(0, 4))
        for label, action in (
            ("Importar archivos de Gemini…", self.import_result),
            ("Pegar resultado", self.paste_result),
            ("Enviar a Scouting", self.publish_selected),
            ("Marcar enviado / pendiente", self.toggle_sent),
            ("Ir al próximo pendiente", self.select_next),
        ):
            ttk.Button(results, text=label, command=action).pack(side="left", padx=(0, 6))

        header = ttk.Frame(frame)
        header.pack(fill="x", pady=(4, 6))
        ttk.Label(header, text="Prompt del partido", font=("Segoe UI", 11, "bold")).pack(side="left")
        ttk.Button(header, text="Copiar prompt", command=self.copy_prompt).pack(side="right")
        self.tabs = ttk.Notebook(frame)
        self.tabs.pack(fill="both", expand=True)
        prompt_frame = ttk.Frame(self.tabs)
        result_frame = ttk.Frame(self.tabs)
        self.tabs.add(prompt_frame, text="Prompt")
        self.tabs.add(result_frame, text="Resultado y validación")
        self.text = tk.Text(prompt_frame, wrap="word", state="disabled", font=("Segoe UI", 10))
        scroll = ttk.Scrollbar(prompt_frame, command=self.text.yview)
        self.text.configure(yscrollcommand=scroll.set)
        scroll.pack(side="right", fill="y")
        self.text.pack(side="left", fill="both", expand=True)
        self.result_text = tk.Text(result_frame, wrap="word", state="disabled", font=("Segoe UI", 10))
        result_scroll = ttk.Scrollbar(result_frame, command=self.result_text.yview)
        self.result_text.configure(yscrollcommand=result_scroll.set)
        result_scroll.pack(side="right", fill="y")
        self.result_text.pack(side="left", fill="both", expand=True)
        ttk.Label(frame, textvariable=self.status, wraplength=920).pack(anchor="w", pady=(8, 0))
        self.poll_recordings()

    def poll_recordings(self):
        entries = saved_clips()
        version = (
            tuple((clip.stem, stat.st_mtime_ns, file_version(clip.with_suffix(".json"))) for clip, stat in entries),
            file_version(RECORDINGS / "orden-manual.sqlite3"),
        )
        if version != self.recordings_version and self.refresh(entries):
            self.recordings_version = version
        self.root.after(RECORDINGS_REFRESH_MS, self.poll_recordings)

    def refresh(self, entries=None):
        entries = saved_clips() if entries is None else entries
        previous_rows = set(self.table.get_children())
        self.clips = {path.stem: path for path, _ in entries}
        try:
            self.numbers, self.sent = number_clips(RECORDINGS, self.clips.values())
        except (OSError, sqlite3.Error) as exc:
            self.status.set(f"No se pudo leer el orden de los partidos: {exc}")
            return False
        self.states.clear()
        for clip in self.clips.values():
            try:
                numbered_video(clip, self.numbers[clip.stem])
            except (OSError, ValueError):
                # The original stays available if the disk cannot create a numbered alias.
                continue
        entries.sort(key=lambda entry: self.numbers[entry[0].stem])
        for row in self.table.get_children():
            if row not in self.clips:
                self.table.delete(row)
        for index, (clip, stat) in enumerate(entries):
            match_id = clip.stem
            report = report_for(clip)
            job = report.get("web_job") or {}
            number = (report.get("analysis") or {}).get("matchNumber")
            filename = f"{self.numbers[match_id]}.mp4"
            label = f"{filename} · Partido {number}" if number is not None else filename
            state = job.get("state")
            if state in {"READY", "AWAITING_USER"} and match_id in self.sent:
                state = "WAITING"
            self.states[match_id] = state
            origin = report.get("source_name") or ("Video en línea" if source_url(report) else "Archivo local")
            values = (origin, datetime.fromtimestamp(stat.st_mtime).strftime("%d/%m %H:%M"),
                      f"{stat.st_size / 1_048_576:.1f} MB", STATUS_LABELS.get(state, state or "Solo MP4"))
            if self.table.exists(match_id):
                self.table.item(match_id, text=label, values=values)
                self.table.move(match_id, "", index)
            else:
                self.table.insert("", index, iid=match_id, text=label, values=values)
        counts = Counter(self.states.values())
        self.next_id = next((key for key, state in self.states.items() if state == "READY"), None)
        next_label = f"{self.numbers[self.next_id]}.mp4" if self.next_id else "ninguno listo"
        latest = f" · Último guardado: {self.numbers[entries[-1][0].stem]}.mp4" if entries else ""
        self.progress.set(
            f"{len(entries)} videos · {counts['VALIDATED']} validados · "
            f"{counts['WAITING'] + counts['AWAITING_USER'] + counts['AGENT_WORKING']} en Gemini · "
            f"{counts['INVALID'] + counts['EXPIRED']} por revisar · Próximo: {next_label}{latest}"
        )
        if not self.table.selection() and self.table.get_children():
            self.table.selection_set(self.next_id or self.table.get_children()[0])
        if previous_rows:
            new_rows = [clip.stem for clip, _ in entries if clip.stem not in previous_rows]
            if new_rows:
                self.table.see(new_rows[-1])
        self.show_prompt()
        return True

    def select_next(self):
        if self.next_id:
            self.select_match(self.next_id)
        else:
            self.status.set("No hay otro partido listo para enviar.")

    def select_match(self, match_id):
        if self.table.exists(match_id):
            self.table.selection_set(match_id)
            self.table.see(match_id)

    def toggle_sent(self):
        if not (clip := self.selected_clip()):
            return
        state = (report_for(clip).get("web_job") or {}).get("state")
        if state not in {"READY", "AWAITING_USER"}:
            self.status.set("Solo puedes marcar como enviado un MP4 listo para Gemini.")
            return
        try:
            mark_sent(RECORDINGS, clip.stem, clip.stem not in self.sent)
        except sqlite3.Error as exc:
            self.status.set(f"No se pudo guardar el estado: {exc}")
            return
        self.refresh()

    def selected_clip(self):
        selection = self.table.selection()
        return self.clips.get(selection[0]) if selection else None

    def show_prompt(self):
        clip = self.selected_clip()
        self.prompt = ""
        display = "Los recortes aparecerán aquí al terminar de grabarse."
        result_display = "Selecciona un partido para ver su estado y resultado."
        if clip:
            report = report_for(clip)
            job = report.get("web_job") or {}
            state = self.states.get(clip.stem)
            result_display = STATUS_LABELS.get(state, state or "Solo MP4")
            if report.get("scouting_published"):
                result_display += "\nEnviado a Scouting."
            if token := job.get("token"):
                parts = saved_team_parts(RECORDINGS, clip.stem, token)
                if parts and state != "VALIDATED":
                    try:
                        _, missing = assemble_team_parts(parts)
                        result_display += f"\nArchivos de equipo recibidos: {4 - len(missing)} de 4."
                        if missing:
                            result_display += "\nFaltan: " + ", ".join(map(str, missing))
                    except ValueError as exc:
                        result_display += "\n\n" + str(exc)
            if job.get("error"):
                result_display += "\n\n" + job["error"]
            if report.get("analysis"):
                result_display += "\n\n" + json.dumps(report["analysis"], ensure_ascii=False, indent=2)
            if web_queue_local.is_web_report(report):
                try:
                    self.prompt = web_queue_local.prompt(
                        clip.with_suffix(".json"), report, video_number=self.numbers[clip.stem],
                    )
                    display = self.prompt
                except (ValueError, KeyError):
                    display = "Captura AI aún está preparando el prompt para este partido."
            else:
                display = "Este MP4 no está en la cola local. Impórtalo en Captura AI para obtener su prompt."
        for widget, value in ((self.text, display), (self.result_text, result_display)):
            if widget.get("1.0", "end-1c") != value:
                widget.configure(state="normal")
                widget.delete("1.0", "end")
                widget.insert("1.0", value)
                widget.configure(state="disabled")

    def clipboard(self, value, status):
        self.root.clipboard_clear()
        self.root.clipboard_append(value)
        self.status.set(status)

    def copy_path(self):
        if clip := self.selected_clip():
            try:
                path = numbered_video(clip, self.numbers[clip.stem])
            except (OSError, ValueError):
                self.clipboard(str(clip), "Ruta del MP4 original copiada. El disco no permitió crear la ruta numerada.")
            else:
                self.clipboard(str(path), f"Ruta de {path.name} copiada para adjuntarla en Gemini.")

    def open_folder(self):
        NUMBERED.mkdir(exist_ok=True)
        os.startfile(NUMBERED)

    def open_source(self):
        if clip := self.selected_clip():
            url = source_url(report_for(clip))
            if url:
                webbrowser.open(url)
            else:
                self.status.set("Este MP4 no tiene un directo de origen guardado.")

    def copy_prompt(self):
        self.show_prompt()
        if self.prompt:
            self.clipboard(self.prompt, "Prompt copiado. Adjunta en Gemini el MP4 del mismo partido.")

    def save_copy(self):
        if not (clip := self.selected_clip()):
            return
        destination = filedialog.asksaveasfilename(
            parent=self.root, initialfile=f"{self.numbers[clip.stem]}.mp4",
            defaultextension=".mp4", filetypes=[("Video MP4", "*.mp4")]
        )
        if not destination:
            return
        target = Path(destination)
        if target.resolve() == clip.resolve() or (target.exists() and target.samefile(clip)):
            self.status.set("El MP4 original ya está en esa ubicación.")
            return
        self.run_background(lambda: copy_video(clip, target), f"Copia guardada en {target}")

    def paste_result(self):
        try:
            body = self.root.clipboard_get().encode("utf-8")
        except tk.TclError:
            self.status.set("Copia la respuesta JSON de Gemini antes de pulsar Pegar resultado.")
            return
        self.send_results([("Portapapeles", lambda: body)])

    def import_result(self):
        inbox = Path(settings.gemini_manual_inbox or "")
        initial_folder = inbox if settings.gemini_manual_inbox and inbox.is_dir() else DOWNLOADS
        filenames = filedialog.askopenfilenames(
            parent=self.root, title="Elige los archivos JSON de los equipos",
            initialdir=initial_folder if initial_folder.is_dir() else RECORDINGS,
            filetypes=[("Resultados de Gemini", ("*.json", "*.txt", "*.md")), ("Todos los archivos", "*")],
        )
        if not filenames:
            return

        def load_file(path):
            with path.open("rb") as stream:
                return stream.read(MAX_RESULT_BYTES + 1)

        paths = map(Path, filenames)
        self.send_results([(path.name, lambda path=path: load_file(path)) for path in paths])

    def send_results(self, files):
        numbers = self.numbers.copy()

        def send():
            matches = {}
            messages = []
            selected = None
            for filename, load_body in files:
                try:
                    result = self.request_result("/manual-import", load_body(), "gemini-manual-import")
                    matches[result["id"]] = result
                except (OSError, ValueError) as exc:
                    messages.append(f"{filename}: {exc}")
            for match_id, result in matches.items():
                selected = match_id
                label = f"{numbers[match_id]}.mp4" if match_id in numbers else match_id
                try:
                    if result["state"] == "VALIDATED":
                        self.publish_result(match_id)
                        messages.append(f"{label}: validado y enviado a Scouting.")
                    elif result["state"] == "PARTIAL":
                        missing = result["missing"]
                        messages.append(f"{label}: {4 - len(missing)} de 4 archivos. Faltan los equipos {', '.join(map(str, missing))}.")
                    else:
                        messages.append(f"{label}: {result.get('error') or 'El JSON no pasó la validación.'}")
                except (OSError, ValueError) as exc:
                    messages.append(f"{label}: {exc}")
            return selected, messages

        def received(result):
            match_id, messages = result
            self.refresh()
            if match_id:
                self.select_match(match_id)
                self.show_prompt()
                self.tabs.select(1)
            return "\n".join(messages)

        self.run_background(send, received)

    def publish_selected(self):
        if clip := self.selected_clip():
            self.run_background(
                lambda: self.publish_result(clip.stem),
                f"{self.numbers[clip.stem]}.mp4 enviado. Scouting lo recogerá automáticamente.",
            )

    @classmethod
    def publish_result(cls, match_id):
        return cls.request_result(f"/{match_id}/publish", b"", "gemini-web-local")

    @staticmethod
    def request_result(path, body, action):
        request = Request(
            f"http://127.0.0.1:{settings.port}/api/gemini-web-local" + path,
            data=body, headers={"X-Scouting-Action": action, "Content-Type": "application/octet-stream"},
        )
        try:
            with urlopen(request, timeout=8) as response:
                return json.load(response)
        except HTTPError as exc:
            detail = json.loads(exc.read()).get("detail", "Captura AI rechazó el resultado.")
            raise ValueError(detail) from exc
        except URLError as exc:
            raise ValueError("Inicia el servicio de Captura AI para poder validar el JSON.") from exc

    def run_background(self, action, success):
        if self.busy:
            return
        self.busy = True
        result = []

        def work():
            try:
                value = action()
            except (OSError, ValueError) as exc:
                result.append((False, str(exc)))
            else:
                result.append((True, value))

        def finish():
            if not result:
                self.root.after(100, finish)
                return
            ok, value = result[0]
            self.busy = False
            message = (success(value) if callable(success) else success) if ok else value
            self.status.set(message)
            if not ok:
                messagebox.showerror("Tamán Keet", message, parent=self.root)

        self.status.set("Procesando…")
        Thread(target=work, daemon=True).start()
        self.root.after(100, finish)


if __name__ == "__main__":
    root = tk.Tk()
    ManualScouting(root)
    root.mainloop()
