"""Desktop OAuth wizard. Credentials never pass through the scouting dashboard."""
import json
import os
import threading
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, ttk
from queue import Empty, Queue

from dotenv import dotenv_values, set_key
from google_auth_oauthlib.flow import InstalledAppFlow
from googleapiclient.discovery import build
from googleapiclient.errors import HttpError

from backend.config import ROOT, settings
from integrations.google_exchange import EMAIL, FILE_ID, FOLDER_TYPE, SCOPES, local_path, save_token


def configure(client, address, folder, monitor, drive_path):
    data = json.loads(client.read_text(encoding="utf-8-sig")).get("installed")
    if (not data or data.get("auth_uri") != "https://accounts.google.com/o/oauth2/auth"
            or data.get("token_uri") != "https://oauth2.googleapis.com/token"):
        raise ValueError("Selecciona un JSON OAuth oficial de tipo Aplicación de escritorio")
    flow = InstalledAppFlow.from_client_config({"installed": data}, SCOPES)
    credential = flow.run_local_server(
        host="127.0.0.1", port=0, timeout_seconds=180, access_type="offline", prompt="consent",
        authorization_prompt_message="", success_message="Google autorizado. Puedes cerrar esta pestaña.",
    )
    if not credential.refresh_token or not credential.has_scopes(SCOPES):
        raise ValueError("Acepta los permisos para crear archivos en Drive y enviar correo por Gmail")
    drive = build("drive", "v3", credentials=credential, cache_discovery=False)
    files = drive.files()
    fields = "id,name,mimeType,capabilities(canAddChildren),trashed"
    if folder:
        selected = files.get(fileId=folder, fields=fields).execute()
    else:
        selected = files.create(body={"name": "TamanKeet-Scouting", "mimeType": FOLDER_TYPE},
                                fields=fields).execute()
    if (selected["mimeType"] != FOLDER_TYPE or selected.get("trashed")
            or not selected.get("capabilities", {}).get("canAddChildren")):
        raise ValueError("La carpeta de Drive debe admitir nuevos archivos")
    appdata = Path(os.environ.get("LOCALAPPDATA", Path.home() / ".config")) / "TamanKeetScouting"
    token = local_path(settings.google_oauth_token_file) if settings.google_oauth_token_file else appdata / "google-oauth-token.json"
    token.parent.mkdir(parents=True, exist_ok=True)
    save_token(token, credential)
    env = ROOT / ".env"
    if not env.exists():
        env.touch()
    for key, value in {
        "ANALYSIS_MODE": "GEMINI_WEB_DRIVE",
        "GOOGLE_OAUTH_CLIENT_FILE": str(client),
        "GOOGLE_OAUTH_TOKEN_FILE": str(token),
        "GOOGLE_DRIVE_FOLDER_ID": selected["id"],
        "GOOGLE_DRIVE_PATH": drive_path,
        "GMAIL_SCOUTING_ADDRESS": address,
        "ALLOW_PAID_API_FALLBACK": "false",
        "GEMINI_GMAIL_MONITOR_ENABLED": str(monitor).lower(),
    }.items():
        if dotenv_values(env).get(key) != value:
            set_key(env, key, value)
    return selected["name"]


def main():
    root = tk.Tk()
    root.title("Tamán Keet · Conectar Google")
    root.columnconfigure(0, weight=1)
    panel = ttk.Frame(root, padding=22)
    panel.grid(sticky="nsew")
    panel.columnconfigure(0, weight=1)
    client = tk.StringVar(value=settings.google_oauth_client_file or "")
    address = tk.StringVar(value=settings.gmail_scouting_address or "")
    folder = tk.StringVar(value=settings.google_drive_folder_id or "")
    drive_path = tk.StringVar(value=settings.google_drive_path or "")
    monitor = tk.BooleanVar(value=settings.gemini_gmail_monitor_enabled)
    status = tk.StringVar(value="Se abrirá Google para autorizar Drive y Gmail.")
    fields = [
        ("JSON OAuth de aplicación de escritorio", client),
        ("Correo que recibirá los avisos", address),
        ("ID de carpeta OAuth existente (vacío para crear una)", folder),
        ("Carpeta local sincronizada para recibir JSON (opcional)", drive_path),
    ]
    for row, (label, value) in enumerate(fields):
        ttk.Label(panel, text=label).grid(row=2*row, sticky="w", pady=(8, 2))
        ttk.Entry(panel, textvariable=value, width=62).grid(row=2*row+1, sticky="ew")
    browse = ttk.Button(panel, text="Elegir JSON", command=lambda: choose_client(client))
    browse.grid(row=1, column=1, padx=(8, 0))
    ttk.Button(panel, text="Elegir carpeta", command=lambda: choose_folder(drive_path)).grid(
        row=7, column=1, padx=(8, 0),
    )
    ttk.Checkbutton(panel, variable=monitor, text="Incluir instrucciones para un monitor de Gmail ya configurado").grid(
        row=8, sticky="w", pady=(10, 0),
    )
    ttk.Label(panel, textvariable=status, wraplength=435).grid(row=10, sticky="w", pady=(12, 0))
    completed = Queue()

    def poll():
        try:
            success, result = completed.get_nowait()
        except Empty:
            root.after(200, poll)
            return
        connect.state(["!disabled"])
        status.set(result)
        if success:
            messagebox.showinfo("Google autorizado", result, parent=root)

    def authorize():
        file = Path(client.get().strip()).expanduser().resolve()
        recipient, folder_id = address.get().strip(), folder.get().strip()
        if not file.is_file() or not EMAIL.fullmatch(recipient):
            status.set("Elige el JSON de OAuth e indica un correo válido.")
            return
        if folder_id and not FILE_ID.fullmatch(folder_id):
            status.set("Pega solo el ID de la carpeta de Drive.")
            return
        if file.is_relative_to(ROOT):
            status.set("Guarda el JSON OAuth fuera del repositorio y vuelve a seleccionarlo.")
            return
        sync_path = drive_path.get().strip()
        if sync_path and not local_path(sync_path).is_dir():
            status.set("Selecciona una carpeta local sincronizada que exista.")
            return
        enable_monitor = monitor.get()
        connect.state(["disabled"])
        status.set("Autoriza la misma cuenta de Google que usarás para el flujo de scouting.")

        def run():
            try:
                name = configure(file, recipient, folder_id, enable_monitor, sync_path)
                completed.put((True, f"Carpeta {name} autorizada. Reinicia Captura AI para aplicar la configuración."))
            except HttpError as exc:
                completed.put((False, f"Drive respondió HTTP {exc.resp.status}. Habilita Drive API y deja el ID vacío para crear una carpeta con este cliente."))
            except ValueError as exc:
                if type(exc) is ValueError:
                    completed.put((False, str(exc)))
                else:
                    completed.put((False, "El JSON de OAuth no es válido o Google denegó la autorización."))
            except Exception as exc:
                completed.put((False, f"Autorización interrumpida ({type(exc).__name__}). Comprueba el proyecto y vuelve a intentarlo."))

        threading.Thread(target=run, daemon=True).start()
        root.after(200, poll)

    connect = ttk.Button(panel, text="Autorizar Google", command=authorize)
    connect.grid(row=9, pady=(15, 0), sticky="w")
    root.mainloop()


def choose_client(target):
    path = filedialog.askopenfilename(title="Selecciona el cliente OAuth", filetypes=[("JSON", "*.json")])
    if path:
        target.set(path)


def choose_folder(target):
    path = filedialog.askdirectory(title="Selecciona la carpeta local sincronizada")
    if path:
        target.set(path)


if __name__ == "__main__":
    main()
