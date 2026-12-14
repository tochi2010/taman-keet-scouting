"""Single-file Windows launcher. Bundles the complete application, not just Gemini."""
import argparse
import ctypes
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import traceback
import zipfile

VERSION = "v6"
HOME = Path(os.environ.get("LOCALAPPDATA", Path.home())) / "TamanKeetScouting"


def install_bundle(target):
    bundle = Path(getattr(sys, "_MEIPASS", Path(__file__).parent)) / "scouting-bundle.zip"
    if target.exists():
        if not (target / "start-all.ps1").is_file() or not (target / "TamanKeet-Gemini-Bridge.exe").is_file():
            raise RuntimeError(f"La carpeta existente está incompleta: {target}. No se sobrescribirá.")
        return
    target.parent.mkdir(parents=True, exist_ok=True)
    staging = Path(tempfile.mkdtemp(prefix="scouting-install-", dir=target.parent))
    try:
        with zipfile.ZipFile(bundle) as archive:
            for item in archive.infolist():
                dest = (staging / item.filename).resolve()
                if not dest.is_relative_to(staging.resolve()):
                    raise RuntimeError("Ruta no válida en el paquete.")
            archive.extractall(staging)
        if not (staging / "start-all.ps1").is_file() or not (staging / "TamanKeet-Gemini-Bridge.exe").is_file():
            raise RuntimeError("El paquete no incluye el lanzador y el puente.")
        try:
            staging.rename(target)
        except OSError:
            if not (target / "start-all.ps1").is_file() or not (target / "TamanKeet-Gemini-Bridge.exe").is_file():
                raise
    finally:
        if staging.exists():
            shutil.rmtree(staging, ignore_errors=True)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--no-browser", action="store_true", help="Start local services only")
    parser.add_argument("--install-dir", type=Path, default=HOME / "versions" / VERSION)
    args = parser.parse_args()
    target = args.install_dir.resolve()
    print(f"Tamán Keet Scouting {VERSION} | {target}", flush=True)
    install_bundle(target)
    if sys.platform == "win32":
        # Avoid passing PyInstaller's private DLL search path to system executables.
        ctypes.windll.kernel32.SetDllDirectoryW(None)
    powershell = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32" / "WindowsPowerShell" / "v1.0" / "powershell.exe"
    cmd = [str(powershell), "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(target / "start-all.ps1"), "-NoDesktop"]
    if args.no_browser:
        cmd.append("-NoBrowser")
    print("Iniciando backend y panel local antes de abrir Gemini...", flush=True)
    result = subprocess.run(cmd, cwd=target)
    if result.returncode:
        raise RuntimeError(f"El inicio de los servicios falló (código {result.returncode}). Revisa {HOME / 'logs'}")
    print("Servicios locales listos: http://127.0.0.1:5173/?vista=captura", flush=True)


if __name__ == "__main__":
    try:
        main()
    except Exception:
        traceback.print_exc()
        if "--no-browser" not in sys.argv:
            try:
                input("Presiona Enter para cerrar. No se borraron tus datos.")
            except (EOFError, KeyboardInterrupt):
                pass
        raise SystemExit(1)
