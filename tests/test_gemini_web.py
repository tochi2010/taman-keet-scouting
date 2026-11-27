import httpx
import pytest
from fastapi.testclient import TestClient

from backend.app import app
from backend.config import ROOT, Settings, settings
from capture import local_vision, signal_scout
from integrations import gemini, nvidia, web_queue
from integrations.drive_bridge import SCORE_FIELDS, read_json, result_schema, validate_result


class Transport:
    def __init__(self):
        self.events = []
        self.fail_notice = False

    def new_id(self):
        return "file_" + str(len(self.events))

    def upload(self, clip, remote_id):
        self.events.append(("upload", clip.stem, remote_id))
        return f"https://drive.google.com/file/d/{remote_id}/view"

    def notify(self, match, url, task_prompt=None):
        self.task_prompt = task_prompt
        self.events.append(("gmail", match))
        if self.fail_notice:
            raise TimeoutError()
        return "gmail_" + match


@pytest.fixture
def workspace(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "analysis_mode", "GEMINI_WEB_DRIVE")
    monkeypatch.setattr(settings, "recordings_dir", str(tmp_path))
    monkeypatch.setattr(settings, "google_drive_path", None)
    monkeypatch.setattr(settings, "gemini_max_inflight", 2)
    monkeypatch.setattr(settings, "gemini_gmail_monitor_enabled", False)

    def fail(*args, **kwargs):
        pytest.fail("Una API de IA intentó usar la red")
    monkeypatch.setattr(httpx, "post", fail)
    monkeypatch.setattr(httpx, "get", fail)
    return tmp_path


def clip(directory, n):
    path = directory / f"partido_{n:012x}.json"
    video = path.with_suffix(".mp4")
    video.write_bytes(b"test-only")
    assert signal_scout.schedule_clip(video, path, {"clip_duration": 120}, print)
    return path


def job(path):
    return read_json(path)["web_job"]


def response(path):
    schema = result_schema()["properties"]["robots"]["items"]
    return {
        **dict.fromkeys(SCORE_FIELDS),
        "matchId": path.stem, "replyToken": job(path)["token"], "matchNumber": "8",
        "redTeams": [101, 102], "blueTeams": [201, 202], "redScore": 0, "blueScore": None,
        "scoreboardEvidence": {"matchNumber": [5], "redTeams": [5], "blueTeams": [5], "redScore": [119]},
        "notes": "Revisión pendiente",
        "robots": [
            dict.fromkeys(schema["required"]) | {"teamNumber": team, "alliance": side, "evidence": {}}
            for team, side in ((101, "red"), (102, "red"), (201, "blue"), (202, "blue"))
        ],
    }


def test_mode_blocks_ai_and_hybrid_even_with_keys_and_fallback(workspace, monkeypatch):
    monkeypatch.setattr(settings, "gemini_api_key", "test")
    monkeypatch.setattr(settings, "nvidia_api_key", "test")
    monkeypatch.setattr(settings, "allow_paid_api_fallback", True)
    assert Settings(_env_file=None).gemini_web_local
    assert Settings(_env_file=ROOT / "API_KEYS.example.txt").gemini_web_local
    calls = [
        (gemini.analyze_image, (b"image",)),
        (gemini.analyze_pit_evidence, (101, "test")),
        (gemini.analyze_match_clip, ("clip",)),
        (nvidia.review_match_clip, ("clip", {})),
        (nvidia.review_local_hive_candidates, ("clip", [])),
        (local_vision.analyze_clip, ("clip",)),
        (signal_scout.submit_clip, ("clip", "report", {}, print)),
    ]
    for run, args in calls:
        with pytest.raises(RuntimeError, match="APIs de IA"):
            run(*args)
    client = TestClient(app)
    report = clip(workspace, 1)
    for action in ("local-vision", "review-local-with-nim"):
        assert client.post(f"/api/streams/reports/{report.stem}/{action}").status_code == 409
    assert client.get(f"/api/streams/reports/{report.stem}/processed-frame").status_code == 409
    assert client.post("/api/ai/analyze-current-frame").status_code == 409
    assert client.post("/api/ai/pit/21229").status_code == 409
    assert [p["name"] for p in client.get("/api/providers").json()] == ["Gemini Web", "Google Drive", "Gmail"]


def test_jobs_persist_hold_multiple_slots_and_accept_late_result(workspace, monkeypatch):
    now = [1000]
    monkeypatch.setattr(web_queue.time, "time", lambda: now[0])
    monkeypatch.setattr(settings, "gemini_result_timeout_seconds", 600)
    transport = Transport()
    first, second, third = [clip(workspace, n) for n in range(1, 4)]
    web_queue.tick(lambda: transport)
    assert [job(path)["state"] for path in (first, second, third)] == ["READY", "READY", "QUEUED"]
    assert [event[0] for event in transport.events] == ["upload", "gmail", "upload", "gmail"]
    web_queue.mark_submitted(first)
    web_queue.mark_submitted(second)
    now[0] += 600
    web_queue.tick(lambda: transport)
    assert [job(path)["state"] for path in (first, second, third)] == ["EXPIRED", "EXPIRED", "READY"]
    bad = response(first) | {"replyToken": "0" * 48}
    with pytest.raises(ValueError, match="no corresponde"):
        web_queue.store_result(first, bad)
    invalid = response(first) | {"redTeams": [101, 101]}
    web_queue.store_result(first, invalid)
    assert job(first)["state"] == "RECEIVED"
    web_queue.tick(lambda: transport)
    assert job(first)["state"] == "INVALID"
    valid = response(first)
    web_queue.store_result(first, valid)
    web_queue.tick(lambda: transport)
    assert job(first)["state"] == "VALIDATED"
    report = read_json(first)
    assert report["analysis"]["redScore"] == 0
    assert report["analysis"]["robots"][0]["endPark"] is None
    assert report["status"] == "NEEDS_REVIEW"
    assert report["raw_analysis"] == valid
    web_queue.tick(lambda: transport)
    assert transport.events.count(("gmail", first.stem)) == 1


def test_uncertain_notification_does_not_send_again_after_restart(workspace):
    path = clip(workspace, 1)
    transport = Transport()
    transport.fail_notice = True
    web_queue.tick(lambda: transport)
    assert job(path)["state"] == "NOTIFY_UNCERTAIN"
    web_queue.tick(lambda: transport)
    assert transport.events.count(("gmail", path.stem)) == 1
    transport.fail_notice = False
    web_queue.retry_notice(path)
    web_queue.tick(lambda: transport)
    assert job(path)["state"] == "READY"
    assert [event[0] for event in transport.events] == ["upload", "gmail", "gmail"]


def test_interrupted_upload_reuses_id_and_sends_only_after_confirmation(workspace, monkeypatch):
    now = [1000]
    monkeypatch.setattr(web_queue.time, "time", lambda: now[0])
    path = clip(workspace, 1)
    transport = Transport()

    def fail(clip, remote_id):
        transport.events.append(("failed", clip.stem, remote_id))
        raise TimeoutError()
    original = transport.upload
    transport.upload = fail
    web_queue.tick(lambda: transport)
    assert job(path)["state"] == "UPLOADING"
    assert len(transport.events) == 1
    now[0] = job(path)["retry_at"] + 1
    transport.upload = original
    web_queue.tick(lambda: transport)
    assert transport.events[0][-1] == transport.events[1][-1]
    assert transport.events[2] == ("gmail", path.stem)


def test_result_requires_real_evidence_and_survives_received_checkpoint(workspace):
    path = clip(workspace, 1)
    transport = Transport()
    web_queue.tick(lambda: transport)
    result = response(path)
    result["robots"][0]["autoTips"] = 0
    with pytest.raises(ValueError, match="autoTips"):
        validate_result(result, path.stem, job(path)["token"], 120)
    result["robots"][0]["evidence"]["autoTips"] = [30]
    result["robots"][0]["track"] = [{"second": 5, "phase": "AUTO", "x": 50, "y": 20}]
    validated = validate_result(result, path.stem, job(path)["token"], 120)
    assert validated["robots"][0]["track"] == result["robots"][0]["track"]

    client = TestClient(app)
    headers = {"X-Scouting-Action": "gemini-web"}
    url = f"/api/gemini-web/{path.stem}"
    assert client.post(url + "/submitted", headers=headers | {"Origin": "https://example.com"}).status_code == 403
    assert client.post(url + "/submitted", headers=headers).status_code == 200
    assert client.post(url + "/result", headers=headers, json=result).status_code == 202
    web_queue.tick(lambda: transport)
    public = client.get(f"/api/streams/reports/{path.stem}").json()
    assert public["web_job"]["state"] == "VALIDATED"
    assert public["analysis"]["robots"][0]["autoTips"] == 0
    assert result["replyToken"] not in str(public)
    assert result["replyToken"] in client.get(url + "/prompt").text


def test_experimental_monitor_includes_job_prompt_without_claiming_execution(workspace, monkeypatch):
    monkeypatch.setattr(settings, "gemini_gmail_monitor_enabled", True)
    path = clip(workspace, 1)
    transport = Transport()
    web_queue.tick(lambda: transport)
    state = job(path)
    assert state["state"] == "AWAITING_TASK"
    assert state["deadline"] > state["timestamps"]["AWAITING_TASK"]
    assert "WAITING" not in state["timestamps"]
    assert path.stem in transport.task_prompt
    assert state["token"] in transport.task_prompt
    assert "scoreboardEvidence" in transport.task_prompt


def test_drive_resumable_status_is_not_followed_as_redirect(monkeypatch):
    from types import SimpleNamespace
    from integrations import google_exchange

    monkeypatch.setattr(settings, "google_drive_folder_id", "test_folder")
    monkeypatch.setattr(settings, "gmail_scouting_address", "scouting@example.com")
    monkeypatch.setattr(google_exchange, "credentials", lambda: SimpleNamespace(valid=True))
    monkeypatch.setattr(google_exchange, "build", lambda service, version, *, http, **kwargs: http.http)
    transport = google_exchange.GoogleExchange()
    assert 308 not in transport.drive.redirect_codes
    assert 307 in transport.drive.redirect_codes
    assert transport.drive.timeout == 60
