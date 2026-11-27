"""Configure Twitch from the local Scouting interface."""

import json
import re
from pathlib import Path
from tempfile import NamedTemporaryFile
from threading import Lock

import httpx
from fastapi import APIRouter, HTTPException, Request
from starlette.concurrency import run_in_threadpool

from backend.config import ROOT, settings

router = APIRouter(prefix="/api/settings/twitch")
KEY_PATTERN = re.compile(r"[A-Za-z0-9_-]{1,128}")
WRITE_LOCK = Lock()


def local_setup(request):
    origins = {
        f"http://{host}:{port}" for host in ("127.0.0.1", "localhost")
        for port in (settings.port, 5173)
    }
    origin = request.headers.get("Origin")
    if (
        not request.client or request.client.host not in {"127.0.0.1", "::1"}
        or request.headers.get("X-Scouting-Action") != "twitch-credentials"
        or (origin not in origins and not (request.method == "GET" and origin is None))
    ):
        raise HTTPException(403, "Abre la configuración de Twitch desde Scouting en esta computadora")


def save_twitch_keys(path: Path, client_id: str, client_secret: str):
    updates = {"TWITCH_CLIENT_ID": client_id, "TWITCH_CLIENT_SECRET": client_secret}
    previous = path.read_text(encoding="utf-8-sig").splitlines() if path.exists() else []
    lines = []
    replaced = set()
    for line in previous:
        match = re.match(r"^\s*(?:export\s+)?(TWITCH_CLIENT_ID|TWITCH_CLIENT_SECRET)\s*=", line)
        if not match:
            lines.append(line)
        elif match[1] not in replaced:
            key = match[1]
            lines.append(f"{key}={updates[key]}")
            replaced.add(key)
    lines.extend(f"{key}={value}" for key, value in updates.items() if key not in replaced)
    temp = None
    try:
        with NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent,
                                prefix=".env.twitch-", delete=False) as stream:
            temp = Path(stream.name)
            stream.write("\n".join(lines) + "\n")
        temp.replace(path)
    finally:
        if temp:
            temp.unlink(missing_ok=True)


def verify_twitch_keys(client_id, client_secret):
    try:
        response = httpx.post(
            "https://id.twitch.tv/oauth2/token",
            data={"client_id": client_id, "client_secret": client_secret, "grant_type": "client_credentials"},
            timeout=8, follow_redirects=False,
        )
    except httpx.RequestError as exc:
        raise HTTPException(502, "No se pudo contactar con Twitch. Inténtalo de nuevo.") from exc
    if response.status_code in {400, 401, 403}:
        raise HTTPException(422, "Twitch rechazó el Client ID o el Client Secret.")
    try:
        accepted = response.is_success and bool(response.json().get("access_token"))
    except (ValueError, AttributeError):
        accepted = False
    if not accepted:
        raise HTTPException(502, "Twitch no pudo verificar las credenciales en este momento.")


@router.get("")
def twitch_status(request: Request):
    local_setup(request)
    return {"configured": bool(settings.twitch_client_id and settings.twitch_client_secret)}


@router.post("")
async def configure_twitch(request: Request):
    local_setup(request)
    body = bytearray()
    async for chunk in request.stream():
        if len(body) + len(chunk) > 2048:
            raise HTTPException(413, "Datos de Twitch demasiado largos.")
        body.extend(chunk)
    try:
        payload = json.loads(body)
        client_id = payload["clientId"].strip()
        client_secret = payload["clientSecret"].strip()
        if not KEY_PATTERN.fullmatch(client_id) or not KEY_PATTERN.fullmatch(client_secret):
            raise ValueError
    except (ValueError, KeyError, AttributeError, TypeError, RecursionError) as exc:
        raise HTTPException(422, "Introduce un Client ID y un Client Secret de Twitch válidos.") from exc

    def verify_and_save():
        verify_twitch_keys(client_id, client_secret)
        with WRITE_LOCK:
            try:
                save_twitch_keys(ROOT / "API_KEYS.txt", client_id, client_secret)
            except OSError as exc:
                raise HTTPException(500, "No se pudo guardar API_KEYS.txt en esta computadora.") from exc
            settings.twitch_client_id = client_id
            settings.twitch_client_secret = client_secret

    await run_in_threadpool(verify_and_save)
    return {"configured": True}
