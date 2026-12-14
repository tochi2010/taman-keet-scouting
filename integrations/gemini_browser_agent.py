"""Experimental, opt-in Gemini Web bridge. No API keys or credential capture."""
import json
import os
import time
import logging
import webbrowser
import traceback
import sys
import tempfile
from pathlib import Path

import httpx
from playwright.sync_api import sync_playwright, TimeoutError as BrowserTimeout

URL = "https://gemini.google.com/app"
DASHBOARD = "http://127.0.0.1:5173/?vista=captura"
BASE = "http://127.0.0.1:8000/api/gemini-web-local"
PROFILE = Path(os.environ.get("LOCALAPPDATA", Path.home())) / "TamanKeetScouting" / "gemini-profile"
HEADERS = {"X-Scouting-Agent": "hermes-local-bridge"}
LOG = logging.getLogger(__name__)
MANAGED = os.environ.get("TAMAN_KEET_MANAGED_BRIDGE") == "1"
STATUS = PROFILE.parent / "gemini-bridge-status.json"
STOP = PROFILE.parent / "gemini-bridge-stop"


stage_key = None
stage_since = None


def report_status(state, message, match_id=None):
    global stage_key, stage_since
    now = time.time()
    if stage_key != (state, match_id):
        stage_key, stage_since = (state, match_id), now
    LOG.info("%s: %s", state, message)
    if MANAGED:
        tmp = STATUS.with_suffix(".tmp")
        try:
            tmp.write_text(json.dumps({"state": state, "message": message, "matchId": match_id, "stageStartedAt": stage_since, "updatedAt": now}, ensure_ascii=False), encoding="utf-8")
            for attempt in range(5):
                try:
                    tmp.replace(STATUS)
                    break
                except PermissionError:
                    if attempt == 4:
                        raise
                    time.sleep(0.1)
        except OSError:
            LOG.warning("No se pudo guardar el estado del panel; el puente seguirá activo.")


def stopping():
    return MANAGED and STOP.exists()


def pause(seconds):
    deadline = time.monotonic() + seconds
    while not stopping() and time.monotonic() < deadline:
        time.sleep(0.25)


def extract_result(text, match_id, token=None):
    """Extract only a matching complete object, never the example/schema."""
    decoder = json.JSONDecoder()
    for i, char in enumerate(text):
        if char != "{":
            continue
        try:
            result, _ = decoder.raw_decode(text[i:])
        except ValueError:
            continue
        if (isinstance(result, dict) and result.get("matchId") == match_id
                and (token is None or result.get("replyToken") == token)
                and isinstance(result.get("robots"), list)
                and len(result["robots"]) == 4):
            return result
    return None


def composer(page):
    return page.locator("rich-textarea [contenteditable=true]:visible, [contenteditable=true][role=textbox]:visible, [contenteditable=true].ql-editor:visible").first


def pause_for_login(page):
    report_status("LOGIN", "Inicia sesión en Google en la ventana de Chrome si es necesario.")
    try:
        page.goto(URL, wait_until="domcontentloaded", timeout=30000)
    except Exception:
        LOG.exception("No se pudo cargar Gemini; puedes recargar la pestaña manualmente.")
    deadline = time.monotonic() + 300
    while not stopping() and time.monotonic() < deadline:
        if composer(page).is_visible():
            import re
            sign_in = page.get_by_role("link", name=re.compile(r"sign in|iniciar sesión|acceder", re.I)).or_(page.get_by_role("button", name=re.compile(r"sign in|iniciar sesión|acceder", re.I)))
            if page.url.startswith("https://gemini.google.com/") and not any(item.is_visible() for item in sign_in.all()):
                return
        page.wait_for_timeout(1000)
    if not stopping():
        raise TimeoutError("No se encontró el editor de Gemini; revisa el inicio de sesión.")


def attach(page, video):
    inputs = page.locator("input[type=file]")
    if inputs.count():
        # Gemini may have multiple inputs; prefer one that accepts video.
        video_input = page.locator("input[type=file][accept*='video']")
        (video_input.first if video_input.count() else inputs.first).set_input_files(str(video))
    else:
        page.get_by_role("button", name=r"Subir archivos").count()
        import re
        page.get_by_role("button", name=re.compile(r"upload|subir|adjuntar|add files", re.I)).first.click(timeout=15000)
        with page.expect_file_chooser(timeout=15000) as chooser:
            page.get_by_text(re.compile(r"^(Upload files|Subir archivos)$", re.I)).last.click()
        chooser.value.set_files(str(video))
    page.get_by_text(video.name, exact=False).first.wait_for(state="visible", timeout=120000)


def analyze(page, job):
    import re
    video = Path(job["clipPath"])
    if not video.is_file() or video.suffix.lower() != ".mp4":
        raise ValueError("MP4 local no disponible")
    page.goto(URL, wait_until="domcontentloaded")
    composer(page).wait_for(state="visible", timeout=30000)
    token_match = re.search(r'replyToken="([^"]+)"', job["prompt"])
    if not token_match:
        raise ValueError("No se encontró el token del prompt")
    token = token_match.group(1)
    report_status("UPLOADING", "Adjuntando MP4 a Gemini", job["id"])
    attach(page, video)
    box = composer(page)
    box.fill(job["prompt"] + "\nPara este envío devuelve un solo objeto JSON completo de los cuatro robots como texto, sin adjuntos ni Markdown.")
    send = page.get_by_role("button", name=re.compile(r"^(send( message)?|enviar( mensaje)?)$", re.I))
    send.first.click(timeout=120000)
    report_status("ANALYZING", "Esperando el análisis de Gemini", job["id"])
    deadline = time.monotonic() + 480
    responses = page.locator("model-response")
    last = None
    stable_since = None
    while time.monotonic() < deadline:
        # Never read the user prompt or the entire page as a model result.
        if responses.count():
            text = responses.last.inner_text(timeout=10000)
            result = extract_result(text, job["id"], token)
            if result is not None:
                if text != last:
                    last, stable_since = text, time.monotonic()
                elif time.monotonic() - stable_since >= 5:
                    return result
        if int(time.monotonic()) % 5 == 0:
            report_status("ANALYZING", "Gemini está procesando; no expone el segundo interno del video.", job["id"])
        page.wait_for_timeout(1000)
    raise TimeoutError("Gemini no entregó un JSON completo dentro del plazo")


def local_services_ready():
    try:
        with httpx.Client(timeout=3, trust_env=False) as client:
            health = client.get("http://127.0.0.1:8000/api/health")
            health.raise_for_status()
            data = health.json()
            if data.get("service") != "taman-keet-ai-scout" or not data.get("ok"):
                return False
            return client.get(DASHBOARD).status_code == 200
    except (httpx.HTTPError, ValueError):
        return False


def run():
    PROFILE.mkdir(parents=True, exist_ok=True)
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(message)s",
        handlers=[logging.StreamHandler(), logging.FileHandler(PROFILE.parent / "gemini-bridge.log", encoding="utf-8")],
    )
    report_status("STARTING", "Verificando los servidores locales.")
    if not local_services_ready():
        raise RuntimeError("No están activos los puertos 5173 y 8000. Abre Iniciar-Scouting-v7.exe, no el ejecutable interno del puente.")
    report_status("STARTING", "Iniciando Chrome y el panel local.")
    with sync_playwright() as p, httpx.Client(timeout=30, headers=HEADERS, trust_env=False) as client:
        # Separate profile; no cookies or passwords copied from personal Chrome.
        context = p.chromium.launch_persistent_context(str(PROFILE), channel="chrome", headless=False)
        try:
            # Keep the dashboard separate from the automated Gemini tab in the same browser/profile.
            dashboard = context.pages[0] if context.pages else context.new_page()
            try:
                dashboard.goto(DASHBOARD, wait_until="domcontentloaded", timeout=15000)
            except Exception:
                LOG.exception("No se pudo abrir el panel local. Puedes recargar su pestaña.")
            page = context.new_page()
            page.bring_to_front()
            pause_for_login(page)
            if not stopping():
                report_status("IDLE", "Gemini disponible; buscando partidos pendientes.")
                if not dashboard.is_closed():
                    dashboard.bring_to_front()
            while not stopping():
                if page.is_closed():
                    raise RuntimeError("La pestaña de Gemini fue cerrada; reinicia el puente.")
                try:
                    response = client.get(BASE + "/agent/next")
                    response.raise_for_status()
                    job = response.json().get("job")
                except httpx.HTTPError:
                    report_status("OFFLINE", "Captura AI no responde; abre la plataforma local.")
                    pause(10)
                    continue
                if not job:
                    report_status("IDLE", "Sin partidos listos. Añade un MP4 o inicia la captura.")
                    pause(5)
                    continue
                try:
                    result = analyze(page, job)
                    response = client.post(BASE + "/agent/" + job["id"] + "/complete",
                                           json={"claimId": job["claimId"], "result": result})
                    response.raise_for_status()
                    report_status("VALIDATING", "JSON recibido; esperando validación local.", job["id"])
                    for _ in range(30):
                        try:
                            workspace = client.get(BASE + "/workspace")
                            workspace.raise_for_status()
                            clip = next((item for item in workspace.json().get("clips", []) if item["id"] == job["id"]), None)
                            if clip and clip["state"] == "VALIDATED":
                                report_status("IDLE", "JSON validado. Puedes revisarlo y enviarlo a Partidos.", job["id"])
                                break
                            if clip and clip["state"] == "INVALID":
                                raise ValueError("JSON rechazado por el validador.")
                        except httpx.HTTPError:
                            pass
                        time.sleep(1)
                    else:
                        report_status("IDLE", "JSON recibido; consulta la validación en Captura.", job["id"])
                except Exception as exc:
                    # Do not retry blocked logins, CAPTCHAs, or ambiguous submissions automatically.
                    report_status("ERROR", "El análisis se detuvo. Revisa Gemini o usa el modo manual.", job["id"])
                    LOG.exception("Trabajo detenido: %s (%s)", job["id"], type(exc).__name__)
                    try:
                        client.post(BASE + "/agent/" + job["id"] + "/fail",
                                    json={"claimId": job["claimId"], "error": "Puente experimental detenido; revisa Gemini y usa el modo manual."}).raise_for_status()
                    except httpx.HTTPError:
                        LOG.warning("La cola recuperará el trabajo al vencer el lease.")
                    raise RuntimeError("Trabajo detenido; revisa el panel local.") from exc
        except Exception:
            # Preserve the browser and console for investigation, but stop submitting jobs.
            LOG.exception("Error del puente; el procesamiento automático quedó detenido.")
            report_status("ERROR", "Puente en pausa por error. Consulta el CMD y gemini-bridge.log; usa Detener antes de reiniciar.")
            try:
                while not stopping() and any(not tab.is_closed() for tab in context.pages):
                    live = next((tab for tab in context.pages if not tab.is_closed()), None)
                    if live is None:
                        break
                    live.wait_for_timeout(500)
            except Exception:
                LOG.exception("Chrome ya no está disponible.")
            raise
        finally:
            try:
                context.close()
            except Exception:
                LOG.warning("Chrome ya estaba cerrado.")


def self_test():
    """Exercise packaged Playwright, Chrome, two tabs, upload and JSON.
    No Google login, network requests, real videos or user profile are involved.
    """
    with tempfile.TemporaryDirectory(prefix="scout-smoke-") as temp:
        root = Path(temp)
        sample = root / "test.mp4"
        sample.write_bytes(b"local smoke-test attachment")
        with sync_playwright() as p:
            context = p.chromium.launch_persistent_context(
                str(root / "profile"), channel="chrome", headless=True)
            try:
                dashboard = context.pages[0] if context.pages else context.new_page()
                dashboard.set_content("<h1>Scouting test</h1>")
                page = context.new_page()
                page.set_content("""<rich-textarea><div contenteditable="true" role="textbox"></div></rich-textarea>
                    <input type="file" accept="video/mp4" onchange="document.querySelector('#filename').textContent=this.files[0].name">
                    <span id="filename"></span><model-response></model-response>""")
                assert dashboard.locator("h1").inner_text() == "Scouting test"
                assert len(context.pages) == 2
                attach(page, sample)
                assert page.locator("#filename").inner_text() == sample.name
                composer(page).fill("Prueba local")
                assert composer(page).inner_text() == "Prueba local"
                expected = {"matchId": "test", "replyToken": "token", "robots": [{}, {}, {}, {}]}
                page.locator("model-response").evaluate("(node, data) => node.textContent = data", json.dumps(expected))
                raw = page.locator("model-response").inner_text()
                assert extract_result(raw, "test", "token") == expected
                assert extract_result(raw, "test", "wrong") is None
                assert extract_result('{"matchId":"test","replyToken":"token","robots":"abcd"}', "test", "token") is None
            finally:
                context.close()
    print("SMOKE TEST OK: Chrome, two tabs, upload, composer and JSON", flush=True)


if __name__ == "__main__":
    if "--self-test" in sys.argv:
        self_test()
        raise SystemExit(0)
    try:
        run()
    except Exception:
        LOG.exception("No se pudo completar el puente.")
        traceback.print_exc()
        report_status("ERROR", "No se pudo completar el puente. Revisa el CMD y gemini-bridge.log.")
        if not stopping():
            try:
                if local_services_ready():
                    webbrowser.open(DASHBOARD)
            except Exception:
                LOG.warning("Abre el panel local manualmente.")
            print("ERROR: revisa %LOCALAPPDATA%\\TamanKeetScouting\\gemini-bridge.log", flush=True)
            if MANAGED:
                while not stopping():
                    time.sleep(0.5)
            else:
                try:
                    input("Presiona Enter para cerrar la consola...")
                except (EOFError, KeyboardInterrupt):
                    pass
        raise SystemExit(1)
    else:
        report_status("STOPPED", "Puente detenido.")
