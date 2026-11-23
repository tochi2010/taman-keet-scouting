"""Bounded Gmail transport for the scouting mailbox."""
import base64
import email
import imaplib
import smtplib
import ssl
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from email import policy

import httpx

from backend.config import settings

MAX_RAW_REPLY = 1_500_000
MAX_MESSAGES = 50
TLS = ssl.create_default_context()
GMAIL = "https://gmail.googleapis.com/gmail/v1/users/me"


def recipient_address():
    return settings.scout_email_recipient or settings.scout_email_address or ""


def oauth_configured():
    return all((settings.scout_gmail_client_id, settings.scout_gmail_client_secret,
                settings.scout_gmail_refresh_token))


class MailboxMismatch(ValueError):
    pass


class BeforeSubmission(Exception):
    pass


def send(message):
    if oauth_configured():
        with gmail_api() as client:
            return client.post("messages/send", json={
                "raw": base64.urlsafe_b64encode(message.as_bytes(policy=policy.SMTP)).decode("ascii"),
            }).raise_for_status().json()["id"]
    submitted = False
    try:
        with smtplib.SMTP_SSL("smtp.gmail.com", 465, timeout=30, context=TLS) as smtp:
            smtp.login(settings.scout_email_address, settings.scout_email_app_password)
            submitted = True
            smtp.send_message(message)
    except (OSError, smtplib.SMTPException) as exc:
        if not submitted:
            raise BeforeSubmission from exc
        raise
    return None


@contextmanager
def gmail_api():
    timeout = httpx.Timeout(35, connect=10)
    with httpx.Client(timeout=timeout) as client:
        token = client.post("https://oauth2.googleapis.com/token", data={
            "grant_type": "refresh_token",
            "client_id": settings.scout_gmail_client_id,
            "client_secret": settings.scout_gmail_client_secret,
            "refresh_token": settings.scout_gmail_refresh_token,
        }).raise_for_status().json()["access_token"]
    with httpx.Client(base_url=GMAIL, timeout=timeout,
                      headers={"Authorization": f"Bearer {token}"}) as client:
        profile = client.get("profile").raise_for_status().json()
        if profile.get("emailAddress", "").casefold() != settings.scout_email_address.casefold():
            raise MailboxMismatch("El token OAuth pertenece a otra cuenta Gmail")
        yield client


def _imap_reply_folder(imap, single_mailbox):
    if single_mailbox:
        status, folders = imap.list()
        if status == "OK":
            for entry in folders:
                if not isinstance(entry, bytes):
                    continue
                flags, _, rest = entry.partition(b") ")
                if b"\\All" in flags.removeprefix(b"(").split():
                    _, _, mailbox = rest.partition(b" ")
                    if mailbox:
                        return mailbox.decode("ascii")
    return "INBOX"


def replies():
    """Read by provider ID without changing read state in the user's mailbox."""
    single_mailbox = recipient_address().casefold() == (settings.scout_email_address or "").casefold()
    if oauth_configured():
        scope = "{in:inbox in:sent}" if single_mailbox else "in:inbox"
        with gmail_api() as client:
            recent = client.get("messages", params={
                "q": f"{scope} newer_than:14d subject:TK-SCOUT-RESULT",
                "maxResults": MAX_MESSAGES,
            }).raise_for_status().json()
            for item in recent.get("messages", []):
                path = f"messages/{item['id']}"
                metadata = client.get(path, params={"format": "metadata"}).raise_for_status().json()
                if metadata.get("sizeEstimate", MAX_RAW_REPLY + 1) > MAX_RAW_REPLY:
                    continue
                raw = client.get(path, params={"format": "raw"}).raise_for_status().json()["raw"]
                if len(raw) <= (MAX_RAW_REPLY * 4 // 3 + 4):
                    yield item["id"], email.message_from_bytes(base64.urlsafe_b64decode(
                        raw + "=" * (-len(raw) % 4)), policy=policy.default)
        return
    with imaplib.IMAP4_SSL("imap.gmail.com", 993, timeout=30, ssl_context=TLS) as imap:
        imap.login(settings.scout_email_address, settings.scout_email_app_password)
        status, _ = imap.select(_imap_reply_folder(imap, single_mailbox), readonly=True)
        if status != "OK":
            raise RuntimeError("Gmail no pudo abrir el buzón de respuestas")
        since = (datetime.now(timezone.utc) - timedelta(days=14)).strftime("%d-%b-%Y")
        status, result = imap.uid("search", None, "SINCE", since, "SUBJECT", "TK-SCOUT-RESULT")
        if status != "OK":
            raise RuntimeError("Gmail no pudo buscar respuestas")
        for uid in reversed(result[0].split()[-MAX_MESSAGES:]):
            # A partial fetch caps transfer size even when a message claims an incorrect size.
            status, payload = imap.uid("fetch", uid, f"(BODY.PEEK[]<0.{MAX_RAW_REPLY + 1}>)")
            raw = next((v[1] for v in payload if isinstance(v, tuple)), b"")
            if status == "OK" and 0 < len(raw) <= MAX_RAW_REPLY:
                yield uid.decode("ascii"), email.message_from_bytes(raw, policy=policy.default)
