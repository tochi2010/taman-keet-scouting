"""Tamán Keet — desktop OpenCV visualization (Windows Tkinter).

Two real sources:
- Backend preview: GET /api/streams/frame, no model/API requests
- Recorded video selected by the user.
Manually drag over a robot to track optical features; drawn wireframes are only
diagnostic region geometry, never robot pose or confirmed team detections.
"""
import argparse
import base64
import queue
import threading
import time
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, ttk
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

import cv2
import numpy as np

from capture.visual_debug import LocalVisualDebugger

BACKEND_FRAME = "http://127.0.0.1:8000/api/streams/frame"
BACKEND_VISION_FRAME = "http://127.0.0.1:8000/api/vision/frame"
DISPLAY_WIDTH = 980
TARGET_FPS = 8


class FrameSource:
    def __init__(self):
        self.stop_event = threading.Event()
        self.worker = None
        self.queue = queue.Queue(maxsize=2)
        self.mode = "LIVE"
        self.name = "Captura AI"
        self.error = None
        self.seq = 0

    def start(self, mode, path=None):
        self.stop()
        self.stop_event = threading.Event()
        self.queue = queue.Queue(maxsize=2)
        self.mode = mode
        self.name = str(path) if path else "Captura AI"
        self.error = None
        self.seq = 0
        stop_event, destination = self.stop_event, self.queue

        def deliver(frame):
            if frame is None or frame.size == 0:
                return
            if frame.shape[1] > DISPLAY_WIDTH:
                height = max(1, round(frame.shape[0] * DISPLAY_WIDTH / frame.shape[1]))
                frame = cv2.resize(frame, (DISPLAY_WIDTH, height), interpolation=cv2.INTER_AREA)
            try:
                destination.put_nowait(frame)
            except queue.Full:
                try:
                    destination.get_nowait()
                except queue.Empty:
                    pass
                try:
                    destination.put_nowait(frame)
                except queue.Full:
                    pass

        def run_live():
            while not stop_event.is_set():
                started = time.monotonic()
                try:
                    # Prefer the frame already processed by the backend's
                    # live robot detector. Fallback is unmodified stream preview.
                    data = None
                    for endpoint in (BACKEND_VISION_FRAME, BACKEND_FRAME):
                        try:
                            request = Request(endpoint + "?ts=" + str(time.time_ns()),
                                              headers={"Cache-Control": "no-store"})
                            with urlopen(request, timeout=2) as response:
                                data = response.read(4 * 1024 * 1024 + 1)
                            break
                        except HTTPError as exc:
                            if exc.code != 404 or endpoint == BACKEND_FRAME:
                                raise
                    if data is None:
                        raise ValueError("Aún no hay fotograma procesado")
                    if len(data) > 4 * 1024 * 1024:
                        raise ValueError("Fotograma del backend demasiado grande")
                    frame = cv2.imdecode(np.frombuffer(data, dtype=np.uint8), cv2.IMREAD_COLOR)
                    if frame is None:
                        raise ValueError("Fotograma JPEG no válido")
                    deliver(frame)
                    self.error = None
                except (HTTPError, URLError, ValueError, OSError) as exc:
                    self.error = "Inicia un stream en Captura AI. " + str(exc)[:125]
                stop_event.wait(max(0.05, 1/TARGET_FPS-(time.monotonic()-started)))

        def run_file():
            cap = cv2.VideoCapture(str(path))
            if not cap.isOpened():
                self.error = "No se pudo abrir el video seleccionado."
                return
            fps = float(cap.get(cv2.CAP_PROP_FPS))
            fps = fps if np.isfinite(fps) and fps > 0 else 25
            stride = max(1, round(fps/TARGET_FPS))
            try:
                while not stop_event.is_set():
                    start = time.monotonic()
                    ok, frame = cap.read()
                    if not ok:
                        self.error = "Video terminado. Selecciona otro archivo o vuelve a abrirlo."
                        break
                    deliver(frame)
                    for _ in range(stride-1):
                        if not cap.grab():
                            break
                    stop_event.wait(max(0, stride/fps-(time.monotonic()-start)))
            finally:
                cap.release()

        self.worker = threading.Thread(
            target=run_live if mode == "LIVE" else run_file,
            name="scout-frame-capture", daemon=True,
        )
        self.worker.start()

    def stop(self):
        if self.worker and self.worker.is_alive():
            self.stop_event.set()
            self.worker.join(timeout=2)
        self.worker = None


class DesktopMonitor:
    def __init__(self, root, source=None):
        self.root = root
        self.root.title("TAMÁN KEET · Visualizador local OpenCV · BIOBUZZ")
        self.root.configure(bg="#080b0e")
        self.root.geometry("1320x860")
        self.root.minsize(940, 650)
        self.feed = FrameSource()
        self.debugger = LocalVisualDebugger()
        self.latest_frame = None
        self.photo = None
        self.drag_start = None
        self.drag_rect = None
        self.image_origin = (0, 0)
        self.last_stats = {}
        self.motion_var = tk.BooleanVar(value=True)
        self.points_var = tk.BooleanVar(value=True)
        self.label_var = tk.StringVar(value="3933")
        self.status_var = tk.StringVar(value="Inicia un directo en Captura AI o abre un video.")
        self.metrics_var = tk.StringVar(value="Sin fotogramas")
        self.hive_var = tk.StringVar(value="HIVE ROJO: —  ·  HIVE AZUL: —")
        self.source_var = tk.StringVar(value="Fuente: Captura AI (127.0.0.1:8000)")
        self._build()
        self.root.protocol("WM_DELETE_WINDOW", self.close)
        if source:
            self.open_file(source)
        else:
            self.switch_live()
        self.root.after(100, self.tick)

    def _make_label(self, parent, title, color="#f4e4c3", size=11, bold=False):
        return tk.Label(parent, text=title, bg="#12171a", fg=color,
                        font=("Segoe UI", size, "bold" if bold else "normal"),
                        anchor="w", justify="left")

    def _build(self):
        toolbar = tk.Frame(self.root, bg="#25180c", pady=14, padx=18)
        toolbar.pack(side="top", fill="x")
        tk.Label(toolbar, text="TAMÁN KEET  /  OPEN CV LIVE",
                 bg="#25180c", fg="#ffd72e", font=("Segoe UI", 15, "bold")).pack(side="left")
        tk.Button(toolbar, text="Directo", command=self.switch_live, bg="#ffd72e",
                  fg="#211607", font=("Segoe UI", 10, "bold"), relief="flat", padx=15).pack(side="right", padx=5)
        tk.Button(toolbar, text="Abrir video…", command=self.choose_file,
                  bg="#43331d", fg="#fff0d1", font=("Segoe UI", 10, "bold"),
                  relief="flat", padx=15).pack(side="right", padx=5)

        main = tk.Frame(self.root, bg="#080b0e", padx=12, pady=12)
        main.pack(fill="both", expand=True)
        sidebar = tk.Frame(main, bg="#12171a", width=275, padx=15, pady=15)
        sidebar.pack(side="right", fill="y", padx=(10, 0))
        sidebar.pack_propagate(False)
        panel = tk.Frame(main, bg="#080b0e")
        panel.pack(side="left", fill="both", expand=True)

        self.canvas = tk.Canvas(panel, bg="#030405", bd=0, highlightthickness=0, cursor="crosshair")
        self.canvas.pack(fill="both", expand=True)
        self.canvas.bind("<ButtonPress-1>", self.drag_begin)
        self.canvas.bind("<B1-Motion>", self.drag_move)
        self.canvas.bind("<ButtonRelease-1>", self.drag_end)

        footer = tk.Frame(panel, bg="#15110e", padx=12, pady=10)
        footer.pack(fill="x", pady=(8, 0))
        tk.Label(footer, textvariable=self.status_var, bg="#15110e", fg="#e6c78a",
                 font=("Segoe UI", 10), anchor="w", wraplength=850,
                 justify="left").pack(fill="x")
        tk.Label(footer, textvariable=self.source_var, bg="#15110e", fg="#b0a48d",
                 font=("Segoe UI", 9), anchor="w").pack(fill="x")

        self._make_label(sidebar, "SEGUIMIENTO MANUAL", "#ffd72e", 13, True).pack(fill="x", pady=(0, 8))
        self._make_label(sidebar, "Escribe un número y dibuja un rectángulo alrededor del robot. "
                         "Se seguirán sus puntos visuales, no su estructura 3D.", size=9).pack(fill="x", pady=(0, 7))
        tk.Entry(sidebar, textvariable=self.label_var, bg="#2e2418", fg="#fff8e8",
                 insertbackground="#ffd72e", relief="flat",
                 font=("Segoe UI", 12)).pack(fill="x", ipady=8)
        tk.Button(sidebar, text="Borrar seguimientos", command=self.reset_tracks,
                  bg="#44311d", fg="#fff0d1", relief="flat").pack(fill="x", pady=9, ipady=5)

        self._make_label(sidebar, "CAPAS VISUALES", "#ffd72e", 12, True).pack(fill="x", pady=(15, 5))
        tk.Checkbutton(sidebar, text="Contornos de movimiento", variable=self.motion_var,
                       bg="#12171a", fg="#f6efde", selectcolor="#56401d",
                       activebackground="#12171a").pack(fill="x")
        tk.Checkbutton(sidebar, text="Puntos ópticos y trayectorias", variable=self.points_var,
                       bg="#12171a", fg="#f6efde", selectcolor="#56401d",
                       activebackground="#12171a").pack(fill="x")

        self._make_label(sidebar, "ESTADO DE OPEN CV", "#ffd72e", 12, True).pack(fill="x", pady=(20, 8))
        self._make_label(sidebar, "", "#f0eee4", 10).pack_forget()
        tk.Label(sidebar, textvariable=self.metrics_var, bg="#12171a", fg="#f0eee4",
                 font=("Consolas", 10), anchor="nw", justify="left", wraplength=238).pack(fill="x")
        self._make_label(sidebar, "HIVE / CALIBRACIÓN", "#ffd72e", 12, True).pack(fill="x", pady=(20, 6))
        tk.Label(sidebar, textvariable=self.hive_var, bg="#12171a", fg="#c9d8ee",
                 font=("Segoe UI", 9), anchor="nw", justify="left", wraplength=238).pack(fill="x")
        self._make_label(sidebar, "LÍMITES", "#ffd72e", 12, True).pack(fill="x", pady=(20, 5))
        self._make_label(sidebar,
                         "Las cajas amarillas son movimiento, NO robots.\n"
                         "Los armazones de color son regiones marcadas a mano.\n"
                         "Los TIPs visibles requieren plantillas A/B calibradas.\n"
                         "Sin YOLO entrenado no hay identidad automática, pose real ni puntuación.",
                         "#d8c5a5", 9).pack(fill="x")

    def switch_live(self):
        self.debugger.reset()
        self.feed.start("LIVE")
        self.latest_frame = None
        self.source_var.set("Fuente: visión local durante match, o vista previa sin detección si aún no comienza")
        self.status_var.set("Esperando fotogramas del backend local. Inicia un stream en Captura AI.")

    def choose_file(self):
        filename = filedialog.askopenfilename(
            title="Video de partido BIOBUZZ",
            filetypes=[("Videos", "*.mp4 *.mkv *.avi *.mov *.ts"), ("Todos", "*.*")],
        )
        if filename:
            self.open_file(filename)

    def open_file(self, filename):
        path = Path(filename).expanduser()
        if not path.is_file():
            messagebox.showerror("Archivo no encontrado", str(path))
            return
        self.debugger.reset()
        self.feed.start("FILE", path=path)
        self.latest_frame = None
        self.source_var.set("Video local: " + path.name)
        self.status_var.set("Reproduciendo video local · dibuja una caja sobre el robot.")

    def reset_tracks(self):
        self.debugger.tracker.reset()
        self.status_var.set("Seguimientos borrados. Selecciona otra región.")

    def drag_begin(self, event):
        if self.latest_frame is None:
            return
        ox, oy = self.image_origin
        self.drag_start = (int(event.x-ox), int(event.y-oy))
        self.drag_rect = self.canvas.create_rectangle(
            event.x, event.y, event.x, event.y,
            outline="#ffe12e", width=2, dash=(5,3),
        )

    def drag_move(self, event):
        if self.drag_start is not None and self.drag_rect is not None:
            ox, oy = self.image_origin
            x0, y0 = self.drag_start
            self.canvas.coords(self.drag_rect, x0+ox, y0+oy, event.x, event.y)

    def drag_end(self, event):
        if self.drag_start is None or self.latest_frame is None:
            return
        if self.drag_rect is not None:
            self.canvas.delete(self.drag_rect)
        self.drag_rect = None
        ox, oy = self.image_origin
        x0, y0 = self.drag_start
        x1, y1 = int(event.x-ox), int(event.y-oy)
        self.drag_start = None
        h, w = self.latest_frame.shape[:2]
        a, b = max(0, min(x0, x1)), max(0, min(y0, y1))
        c, d = min(w, max(x0, x1)), min(h, max(y0, y1))
        try:
            tr = self.debugger.mark(self.latest_frame, (a, b, c-a, d-b), self.label_var.get())
            self.status_var.set(f"Marcada {tr.label} · siguiendo {len(tr.points)} puntos ópticos. No es identificación automática.")
        except ValueError as exc:
            self.status_var.set(str(exc))

    def tick(self):
        try:
            newest = None
            while True:
                try:
                    newest = self.feed.queue.get_nowait()
                except queue.Empty:
                    break
            if newest is not None:
                self.latest_frame = newest
                drawn, data = self.debugger.process(
                    newest, motion=self.motion_var.get(), keypoints=self.points_var.get(),
                )
                self.last_stats = data
                ok, encoded = cv2.imencode(".png", drawn,
                                           [int(cv2.IMWRITE_PNG_COMPRESSION), 1])
                if ok:
                    self.photo = tk.PhotoImage(
                        data=base64.b64encode(encoded.tobytes()).decode("ascii"),
                        format="png",
                    )
                    self.canvas.delete("image")
                    ox = max(0, (self.canvas.winfo_width()-drawn.shape[1])//2)
                    oy = max(0, (self.canvas.winfo_height()-drawn.shape[0])//2)
                    self.image_origin = (ox, oy)
                    self.canvas.create_image(ox, oy, image=self.photo, anchor="nw", tags="image")
                    self.canvas.tag_lower("image")
                self.metrics_var.set(
                    f"Fotogramas: {data['frames']}\n"
                    f"Cortes de cámara: {data['scene_cuts']}\n"
                    f"Zonas manuales: {data['manual_regions']}\n"
                    f"Tracking activo: {data['regions_tracking']}\n"
                    f"Contornos móviles: {data['generic_motion_candidates']}"
                )
                counts = data["hive_counts"]
                states = data["hive_states"]
                def format_side(side):
                    n = counts.get(side)
                    return f"{side.upper()}: {'sin calibrar' if n is None else str(n)+' TIP(s) visuales'} / estado {states.get(side) or '?'}"
                self.hive_var.set(format_side("red") + "\n" + format_side("blue"))
                if self.feed.error is None:
                    self.status_var.set(
                        "OpenCV funcionando · cajas de movimiento, puntos ópticos y HIVE. "
                        "Los números de equipo son manuales, no detecciones confirmadas."
                    )
            elif self.feed.error:
                self.status_var.set(self.feed.error)
        except Exception as exc:
            self.status_var.set("Error de visualización: " + str(exc)[:200])
        self.root.after(125, self.tick)

    def close(self):
        self.feed.stop()
        self.root.destroy()


def main(argv=None):
    parser = argparse.ArgumentParser(description="Taman Keet desktop CV visualization")
    parser.add_argument("--file", type=Path, help="Video local en vez de Captura AI")
    args = parser.parse_args(argv)
    root = tk.Tk()
    DesktopMonitor(root, source=args.file)
    root.mainloop()


if __name__ == "__main__":
    main()
