"""OAuth and transport for Drive and Gmail. Gemini has no API client here."""
import base64
import re
from email.message import EmailMessage
from pathlib import Path

from google.auth.transport.requests import Request
from google_auth_httplib2 import AuthorizedHttp
from httplib2 import Http
from google.oauth2.credentials import Credentials
from googleapiclient.discovery import build
from googleapiclient.errors import HttpError
from googleapiclient.http import MediaFileUpload

from backend.config import ROOT, settings

SCOPES = (
    "https://www.googleapis.com/auth/drive.file",
    "https://www.googleapis.com/auth/gmail.send",
)
FOLDER_TYPE = "application/vnd.google-apps.folder"
FILE_ID = re.compile(r"[A-Za-z0-9_-]{1,200}")
EMAIL = re.compile(r"[^\s@<>,;]+@[^\s@<>,;]+\.[^\s@<>,;]+")


def local_path(value):
    return ROOT / Path(value).expanduser()


def connection_settings():
    return {
        "driveFolder": bool(settings.google_drive_folder_id),
        "oauthClient": bool(settings.google_oauth_client_file
                            and local_path(settings.google_oauth_client_file).is_file()),
        "oauthToken": bool(settings.google_oauth_token_file
                           and local_path(settings.google_oauth_token_file).is_file()),
        "recipient": bool(settings.gmail_scouting_address and EMAIL.fullmatch(settings.gmail_scouting_address)),
    }


def credentials():
    if not settings.google_oauth_token_file:
        raise ValueError("Autoriza Google con el asistente")
    path = local_path(settings.google_oauth_token_file)
    if not path.is_file():
        raise ValueError("Autoriza Google con el asistente")
    return Credentials.from_authorized_user_file(str(path), SCOPES)


def save_token(path, credential):
    from integrations.drive_bridge import atomic_json
    import json
    atomic_json(path, json.loads(credential.to_json()))


class GoogleExchange:
    def __init__(self):
        self.parent = settings.google_drive_folder_id
        self.recipient = settings.gmail_scouting_address
        if not self.parent or not FILE_ID.fullmatch(self.parent):
            raise ValueError("Configura una carpeta de Drive autorizada con el asistente")
        if not self.recipient or not EMAIL.fullmatch(self.recipient):
            raise ValueError("Configura la dirección de Gmail con el asistente")
        credential = credentials()
        if not credential.valid:
            import requests
            with requests.Session() as session:
                request = Request(session)
                credential.refresh(lambda **kwargs: request(timeout=30, **kwargs))
            save_token(local_path(settings.google_oauth_token_file), credential)
        drive_http = Http(timeout=60)
        # Drive uses 308 for resumable upload progress, without a Location header.
        drive_http.redirect_codes = drive_http.redirect_codes - {308}
        self.drive = build("drive", "v3", http=AuthorizedHttp(credential, http=drive_http), cache_discovery=False)
        self.gmail = build("gmail", "v1", http=AuthorizedHttp(credential, http=Http(timeout=30)), cache_discovery=False)

    def new_id(self):
        return self.drive.files().generateIds(count=1, space="drive").execute()["ids"][0]

    def upload(self, clip, remote_id):
        fields = "id,webViewLink,size,mimeType,parents,trashed"
        media = MediaFileUpload(str(clip), mimetype="video/mp4", chunksize=8*1024*1024, resumable=True)
        try:
            request = self.drive.files().create(
                body={"id": remote_id, "name": clip.name, "parents": [self.parent]},
                media_body=media, fields=fields,
            )
            remote = None
            while remote is None:
                _, remote = request.next_chunk(num_retries=1)
        except HttpError as exc:
            if exc.resp.status != 409:
                raise
            remote = self.drive.files().get(fileId=remote_id, fields=fields).execute()
        finally:
            media.stream().close()
        if (remote.get("id") != remote_id or remote.get("mimeType") != "video/mp4"
                or remote.get("trashed") or self.parent not in remote.get("parents", [])
                or int(remote.get("size", -1)) != clip.stat().st_size):
            raise ValueError("Drive no confirmó el MP4 completo en la carpeta configurada")
        return f"https://drive.google.com/file/d/{remote_id}/view"

    def notify(self, match_id, url, task_prompt=None):
        message = EmailMessage()
        message["To"] = self.recipient
        message["Subject"] = f"[Tamán Keet] MP4 disponible: {match_id}"
        text = f"El MP4 está disponible en Drive: {url}\n\n"
        if task_prompt:
            text += "Solicitud de Tamán Keet para el monitor de Gmail.\n\n" + task_prompt
        else:
            text += (
                "Abre Captura AI, copia las instrucciones del partido y adjunta el video en Gemini Web. "
                "Este aviso requiere que envíes el MP4 en el chat."
            )
        message.set_content(text)
        body = {"raw": base64.urlsafe_b64encode(message.as_bytes()).decode("ascii")}
        return self.gmail.users().messages().send(userId="me", body=body).execute()["id"]
