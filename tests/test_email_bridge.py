import json
from email.message import EmailMessage

import pytest

from backend.email_bridge import _extract_json, validate_result


def valid_payload():
    return {
        "matchNumber": "Q12",
        "redTeams": [3933, 21229],
        "blueTeams": [11111, 22222],
        "redScore": None,
        "blueScore": None,
        "robots": [
            {
                "teamNumber": 3933,
                "autoLeave": True,
                "autoTips": 3,
                "teleopTips": 0,
                "evidence": {"autoLeave": [12.5], "autoTips": [17, 26, 28]},
            }
        ],
        "notes": "Only observed actions",
    }


def test_valid_json_preserves_timestamped_metrics_only():
    data = validate_result(valid_payload())
    assert data["robots"][0]["autoLeave"] is True
    assert data["robots"][0]["autoTips"] == 3
    assert "teleopTips" not in data["robots"][0]  # no evidence != zero


def test_reject_duplicate_alliances():
    data = valid_payload()
    data["blueTeams"] = [3933, 22222]
    with pytest.raises(ValueError):
        validate_result(data)


def test_reject_invalid_robot_number():
    data = valid_payload()
    data["robots"][0]["teamNumber"] = 9999
    with pytest.raises(ValueError):
        validate_result(data)


def test_reject_invalid_evidence():
    data = valid_payload()
    data["robots"][0]["evidence"]["autoLeave"] = [-1]
    assert "autoLeave" not in validate_result(data)["robots"][0]


def test_accept_attached_json():
    message = EmailMessage()
    message["Subject"] = "TK-SCOUT-RESULT partido_000000000001"
    message.set_content("Attached result")
    message.add_attachment(json.dumps(valid_payload()).encode(), maintype="application",
                           subtype="json", filename="result.json")
    assert _extract_json(message)["matchNumber"] == "Q12"


def test_does_not_accept_unstructured_text():
    message = EmailMessage()
    message.set_content("I saw two robots and counted 5 tips")
    assert _extract_json(message) is None


@pytest.fixture
def bridge(tmp_path, monkeypatch):
    from backend import email_bridge as bridge

    monkeypatch.setattr(bridge.settings, "recordings_dir", str(tmp_path))
    monkeypatch.setattr(bridge.settings, "scout_email_enabled", True)
    monkeypatch.setattr(bridge.settings, "scout_email_address", "recorder@example.com")
    monkeypatch.setattr(bridge.settings, "scout_email_recipient", "analyst@example.com")
    monkeypatch.setattr(bridge.settings, "scout_email_app_password", "mock-password")
    monkeypatch.setattr(bridge, "_duration", lambda _: 120.0)
    return bridge


def mock_match(bridge):
    path = bridge.ROOT / bridge.settings.recordings_dir / "partido_000000000001.json"
    path.write_text(json.dumps({"source": "fixture", "status": "RECORDED", "analysis": None,
                                "start_seconds": 1, "results_seconds": 121}), encoding="utf-8")
    path.with_suffix(".mp4").write_bytes(b"mock-binary-video")
    bridge.dispatch_match(path)
    return path


def reply_for(path, request, payload=None):
    import re

    data = valid_payload() if payload is None else payload
    data = {**data, "matchId": path.stem,
            "replyToken": re.search(r"replyToken to ([\w-]+)", request.get_body().get_content())[1]}
    message = EmailMessage()
    message["From"] = "Analyst <analyst@example.com>"
    message["To"] = "recorder@example.com"
    message["Subject"] = f"TK-SCOUT-RESULT {path.stem}"
    message.set_content("Adjunto")
    attachment = json.dumps(data, indent=2).encode()
    message.add_attachment(attachment, maintype="application", subtype="json", filename="scouting.json")
    return message, attachment


def test_send_inbox_api_integration_and_duplicate(bridge, monkeypatch):
    from backend.app import app
    from fastapi.testclient import TestClient

    request = []
    monkeypatch.setattr(bridge.scout_mail, "send", request.append)
    monkeypatch.setattr(bridge, "work_images", lambda *_: [("fotogramas-marcador.jpg", b"mock-still")])
    path = mock_match(bridge)
    original = path.read_bytes()
    bridge.send_match(path)
    bridge.dispatch_match(path)
    bridge.send_match(path)
    assert len(request) == 1
    assert request[0]["To"] == "analyst@example.com"
    assert request[0]["Subject"] == f"TK-SCOUT-REQUEST {path.stem}"
    video, still = list(request[0].iter_attachments())
    assert video.get_payload(decode=True) == b"mock-binary-video"
    assert still.get_content_type() == "image/jpeg"
    assert still.get_filename() == "fotogramas-marcador.jpg"
    assert still.get_payload(decode=True) == b"mock-still"

    message, payload = reply_for(path, request[0])
    monkeypatch.setattr(bridge.scout_mail, "replies", lambda: iter([("1", message)]))
    assert bridge.poll_replies() == 1
    assert bridge.poll_replies() == 0
    assert path.read_bytes() == original
    assert next((bridge._folder() / "audit").glob("*.json")).read_bytes() == payload

    client = TestClient(app)
    status = client.get("/api/email-bridge/status").json()["matches"][0]
    assert status["state"] == "ready"
    assert status["evidenceSheets"] == 1
    assert all(status[key] for key in ("recordedAt", "sentAt", "waitingAt", "receivedAt", "validatedAt"))
    assert "token" not in status and "expectedSender" not in status
    summary = client.get("/api/streams/reports").json()[0]
    assert summary["matchNumber"] == "12"
    assert summary["resultSource"] == "gmail"
    assert summary["status"] == "INCOMPLETE"
    detail = client.get(f"/api/streams/reports/{path.stem}?compact=true").json()
    assert detail["reviewed_analysis"]["robots"][0]["autoLeave"] is True
    assert "teleopTips" not in detail["reviewed_analysis"]["robots"][0]


def test_incomplete_and_wrong_token(bridge, monkeypatch):
    request = []
    monkeypatch.setattr(bridge.scout_mail, "send", request.append)
    path = mock_match(bridge)
    bridge.send_match(path)
    data = valid_payload()
    data["redTeams"] = [3933, None]
    message, _ = reply_for(path, request[0], data)
    message.replace_header("From", "spoof@example.com")
    assert not bridge._ingest("1", message)
    message, _ = reply_for(path, request[0], data)
    forged = _extract_json(message)
    forged["replyToken"] = "not-the-secret"
    list(message.iter_attachments())[0].set_content(json.dumps(forged).encode(),
                                                    maintype="application", subtype="json")
    list(message.iter_attachments())[0].add_header("Content-Disposition", "attachment", filename="scouting.json")
    assert not bridge._ingest("2", message)
    assert not (bridge._folder() / "audit").exists()
    message, _ = reply_for(path, request[0], data)
    assert bridge._ingest("3", message)
    assert bridge.pipeline_status()["matches"][0]["state"] == "incomplete"
    from backend.app import stream_report
    assert stream_report(path.stem, compact=True)["reviewed_analysis"] is None
    message, _ = reply_for(path, request[0])
    assert bridge._ingest("4", message)
    assert bridge.pipeline_status()["matches"][0]["state"] == "ready"


def test_reject_duplicate_keys_nonfinite_and_out_of_bounds_evidence():
    from backend.email_bridge import _decode_result

    for invalid in (b'{"k":1,"k":2}', b'{"k":NaN}', b'[]', b'{"k":'):
        with pytest.raises(ValueError):
            _decode_result(invalid)
    data = valid_payload()
    data["redScore"] = 50
    data["evidence"] = {"redScore": [119]}
    assert validate_result(data, 120)["redScore"] == 50
    assert validate_result(data, 110)["redScore"] is None
    assert "autoLeave" not in validate_result(data, 10)["robots"][0]


def test_retryable_error_and_ambiguous_send(bridge, monkeypatch):
    import smtplib

    def refused(_):
        raise smtplib.SMTPDataError(451, b"transient")

    path = mock_match(bridge)
    monkeypatch.setattr(bridge.scout_mail, "send", refused)
    monkeypatch.setattr(bridge.time, "time", lambda: 100)
    bridge.send_match(path)
    job = bridge._load(path.stem)
    assert job["state"] == "queued" and job["retryAt"] == 115
    assert not job.get("sentAt")

    def disconnected(_):
        raise smtplib.SMTPServerDisconnected()

    monkeypatch.setattr(bridge.scout_mail, "send", disconnected)
    monkeypatch.setattr(bridge.time, "time", lambda: 116)
    bridge.send_match(path)
    assert bridge._load(path.stem)["state"] == "uncertain"
    assert not bridge.retry(path.stem)
    assert not bridge._load(path.stem).get("sentAt")


def test_fallback_uses_one_configured_gemini_call_and_persists_result(bridge, monkeypatch):
    from integrations import gemini

    path = mock_match(bridge)
    sent = []
    monkeypatch.setattr(bridge.scout_mail, "send", sent.append)
    bridge.send_match(path)
    monkeypatch.setattr(bridge.settings, "scout_email_fallback_minutes", 1)
    monkeypatch.setattr(bridge.settings, "gemini_api_key", "mock-key")
    monkeypatch.setattr(bridge.time, "time", lambda: 2_000_000_000)
    calls = []

    def analyze(clip, **kwargs):
        calls.append((clip, kwargs["pipeline_model"]))
        return valid_payload()

    monkeypatch.setattr(gemini, "analyze_match_clip", analyze)
    bridge._fallback(path.stem)
    bridge._fallback(path.stem)
    assert calls == [(path.with_suffix(".mp4"), bridge.settings.scout_email_fallback_model)]
    assert bridge.result_for(path.stem)[1] == "gemini"

    late = valid_payload()
    late["robots"][0]["autoTips"] = 2
    late["robots"][0]["evidence"]["teleopTips"] = [60]
    message, _ = reply_for(path, sent[0], late)
    assert bridge._ingest("late", message)
    analysis, source = bridge.result_for(path.stem)
    assert source == "gmail"
    assert analysis["robots"][0]["autoTips"] == 3
    assert analysis["robots"][0]["teleopTips"] == 0


@pytest.mark.parametrize("single_mailbox", [False, True])
def test_gmail_oauth_transport(bridge, monkeypatch, single_mailbox):
    import base64
    from email import message_from_bytes, policy

    import httpx

    if single_mailbox:
        monkeypatch.setattr(bridge.settings, "scout_email_recipient", None)
    for key in ("client_id", "client_secret", "refresh_token"):
        monkeypatch.setattr(bridge.settings, f"scout_gmail_{key}", f"mock-{key}")
    sent = []
    inbox = []
    client = httpx.Client

    def handler(request):
        if request.url.host == "oauth2.googleapis.com":
            assert request.url.path == "/token"
            return httpx.Response(200, json={"access_token": "mock-access"})
        assert request.headers["Authorization"] == "Bearer mock-access"
        tail = request.url.path.removeprefix("/gmail/v1/users/me/")
        if tail == "profile":
            return httpx.Response(200, json={"emailAddress": "recorder@example.com"})
        if tail == "messages/send":
            raw = json.loads(request.content)["raw"]
            sent.append(message_from_bytes(base64.urlsafe_b64decode(raw), policy=policy.default))
            return httpx.Response(200, json={"id": "outbound"})
        if tail == "messages":
            scope = "{in:inbox in:sent}" if single_mailbox else "in:inbox"
            assert request.url.params["q"] == f"{scope} newer_than:14d subject:TK-SCOUT-RESULT"
            return httpx.Response(200, json={"messages": [{"id": "inbound"}]})
        assert tail == "messages/inbound"
        if request.url.params["format"] == "metadata":
            return httpx.Response(200, json={"sizeEstimate": len(inbox[0])})
        return httpx.Response(200, json={"raw": base64.urlsafe_b64encode(inbox[0]).decode()})

    monkeypatch.setattr(bridge.scout_mail.httpx, "Client",
                        lambda **kwargs: client(transport=httpx.MockTransport(handler), **kwargs))
    path = mock_match(bridge)
    bridge.send_match(path)
    assert len(sent) == 1
    expected_recipient = "recorder@example.com" if single_mailbox else "analyst@example.com"
    assert sent[0]["To"] == expected_recipient
    message, _ = reply_for(path, sent[0])
    if single_mailbox:
        message.replace_header("From", expected_recipient)
        assert not bridge._ingest("outgoing-request", sent[0])
    inbox.append(message.as_bytes(policy=policy.SMTP))
    assert bridge.poll_replies() == 1
    assert bridge.poll_replies() == 0


def test_imap_single_mailbox_uses_localized_all_mail():
    from imaplib import IMAP4_SSL
    from unittest.mock import Mock

    from backend.scout_mail import _imap_reply_folder

    imap = Mock(spec=IMAP4_SSL)
    imap.list.return_value = ("OK", [b'(\\All \\HasNoChildren) "/" "[Gmail]/Todos"'])
    assert _imap_reply_folder(imap, True) == '"[Gmail]/Todos"'
    assert _imap_reply_folder(imap, False) == "INBOX"
    imap.list.return_value = ("NO", [])
    assert _imap_reply_folder(imap, True) == "INBOX"
