"""Tests for the local Gemini Web queue (MP4 local, no Drive/Gmail)."""
import json
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from backend.app import app, require_legacy
from backend.config import settings
from capture import signal_scout
from integrations import web_queue_local
from integrations.drive_bridge import atomic_json


@pytest.fixture(autouse=True)
def reset_settings(monkeypatch):
    monkeypatch.setattr(settings, "analysis_mode", "GEMINI_WEB_LOCAL")
    monkeypatch.setattr(settings, "gemini_max_inflight", 3)
    monkeypatch.setattr(settings, "gemini_result_poll_seconds", 1)
    monkeypatch.setattr(settings, "gemini_result_timeout_seconds", 30)
    yield


@pytest.fixture
def tmp_recordings(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "recordings_dir", str(tmp_path))
    return tmp_path


def make_report(path, **overrides):
    base = {
        "source": "test",
        "clip": str(path.with_suffix(".mp4")),
        "clip_duration": 120.0,
        "start_seconds": 0,
        "results_seconds": 120,
        "status": "QUEUED",
        "analysis": None,
        "analysis_mode": "GEMINI_WEB_LOCAL",
    }
    base.update(overrides)
    atomic_json(path, base)
    return base


def test_enqueue_creates_web_job(tmp_recordings):
    clip = tmp_recordings / "partido_abcdef123456.mp4"
    clip.write_bytes(b"fake mp4")
    report_path = clip.with_suffix(".json")
    make_report(report_path)

    ok = web_queue_local.enqueue(report_path, json.loads(report_path.read_text()))
    assert ok is True

    report = json.loads(report_path.read_text())
    assert report["analysis_mode"] == "GEMINI_WEB_LOCAL"
    assert report["web_job"]["state"] == "QUEUED"
    assert report["web_job"]["attempts"] == 0


def test_local_web_mode_blocks_legacy_ai_endpoints():
    from fastapi import HTTPException
    with pytest.raises(HTTPException) as error:
        require_legacy()
    assert error.value.status_code == 409


def test_enqueue_idempotent(tmp_recordings):
    clip = tmp_recordings / "partido_fedcba654321.mp4"
    clip.write_bytes(b"fake mp4")
    report_path = clip.with_suffix(".json")
    make_report(report_path)

    web_queue_local.enqueue(report_path, json.loads(report_path.read_text()))
    ok2 = web_queue_local.enqueue(report_path, json.loads(report_path.read_text()))
    assert ok2 is False


def test_detected_match_clip_enters_local_queue_without_legacy_analysis(tmp_recordings):
    clip = tmp_recordings / "partido_abcdefabcdef.mp4"
    clip.write_bytes(b"fake mp4")
    report_path = clip.with_suffix(".json")
    report = make_report(report_path)

    assert signal_scout.schedule_clip(clip, report_path, report, lambda _: None) is True
    saved = json.loads(report_path.read_text())
    assert saved["analysis_mode"] == "GEMINI_WEB_LOCAL"
    assert saved["web_job"]["state"] == "QUEUED"


def test_write_state_updates_analysis_stage(tmp_recordings):
    clip = tmp_recordings / "partido_123456789abc.mp4"
    clip.write_bytes(b"fake mp4")
    report_path = clip.with_suffix(".json")
    make_report(report_path)

    web_queue_local.enqueue(report_path, json.loads(report_path.read_text()))
    web_queue_local.write_state(report_path, json.loads(report_path.read_text()), "READY")
    report = json.loads(report_path.read_text())
    assert report["web_job"]["state"] == "READY"
    # Check the meaningful text while avoiding terminal/source encoding issues
    # around the decorative middle dot used in the stage label.
    stage = report["analysis_stage"]
    assert stage.startswith("Gemini Web Local: MP4 listo")
    assert stage.endswith("abre Gemini Web y adjunta el video")
    assert report["status"] == "WAITING_RETRY"


def test_jobs_yields_only_local_reports(tmp_recordings):
    clip1 = tmp_recordings / "partido_aaaaaaaaaaaa.mp4"
    clip1.write_bytes(b"fake mp4")
    report1 = clip1.with_suffix(".json")
    make_report(report1, analysis_mode="GEMINI_WEB_LOCAL")
    web_queue_local.enqueue(report1, json.loads(report1.read_text()))

    clip2 = tmp_recordings / "partido_bbbbbbbbbbbbbb.mp4"
    clip2.write_bytes(b"fake mp4")
    report2 = clip2.with_suffix(".json")
    make_report(report2, analysis_mode="GEMINI_WEB_DRIVE")

    jobs = list(web_queue_local.jobs())
    assert len(jobs) == 1
    assert jobs[0][0].stem == "partido_aaaaaaaaaaaa"


def test_accept_pending_validates_and_marks_validated(tmp_recordings):
    clip = tmp_recordings / "partido_cccccccccccc.mp4"
    clip.write_bytes(b"fake mp4")
    report_path = clip.with_suffix(".json")
    make_report(report_path)

    web_queue_local.enqueue(report_path, json.loads(report_path.read_text()))
    report = json.loads(report_path.read_text())
    token = "a" * 48
    report["web_job"]["token"] = token
    web_queue_local.write_state(report_path, report, "READY")

    from integrations.drive_bridge import result_schema
    raw = {
        "matchId": "partido_cccccccccccc",
        "replyToken": token,
        "scoreboardEvidence": {
            "matchNumber": [60.0],
            "redTeams": [60.0],
            "blueTeams": [60.0],
            "redScore": [60.0],
            "blueScore": [60.0],
            "redAutoPoints": [60.0],
            "redTeleopPoints": [60.0],
            "redEndgamePoints": [60.0],
            "blueAutoPoints": [60.0],
            "blueTeleopPoints": [60.0],
            "blueEndgamePoints": [60.0],
        },
        "matchNumber": "Q-1",
        "redTeams": [21229, 21230],
        "blueTeams": [21231, 21232],
        "redScore": 120,
        "blueScore": 110,
        "redAutoPoints": 30,
        "redTeleopPoints": 60,
        "redEndgamePoints": 30,
        "blueAutoPoints": 25,
        "blueTeleopPoints": 55,
        "blueEndgamePoints": 30,
        "robots": [
            {"teamNumber": 21229, "alliance": "red", "startSpot": None, "autoLeave": None, "autoPark": None, "autoLaunched": None, "autoTips": None, "teleopLaunched": None, "teleopTips": None, "gardenElements": None, "launchAccuracy": None, "defensePlayed": None, "flowerElements": None, "flowerNectar": None, "endPark": None, "driverSkill": None, "robotSpeed": None, "tags": None, "notes": None, "drivetrainType": None, "pitCanLaunch": None, "pitCanFlower": None, "pitNotes": None, "evidence": {}, "track": []},
            {"teamNumber": 21230, "alliance": "red", "startSpot": None, "autoLeave": None, "autoPark": None, "autoLaunched": None, "autoTips": None, "teleopLaunched": None, "teleopTips": None, "gardenElements": None, "launchAccuracy": None, "defensePlayed": None, "flowerElements": None, "flowerNectar": None, "endPark": None, "driverSkill": None, "robotSpeed": None, "tags": None, "notes": None, "drivetrainType": None, "pitCanLaunch": None, "pitCanFlower": None, "pitNotes": None, "evidence": {}, "track": []},
            {"teamNumber": 21231, "alliance": "blue", "startSpot": None, "autoLeave": None, "autoPark": None, "autoLaunched": None, "autoTips": None, "teleopLaunched": None, "teleopTips": None, "gardenElements": None, "launchAccuracy": None, "defensePlayed": None, "flowerElements": None, "flowerNectar": None, "endPark": None, "driverSkill": None, "robotSpeed": None, "tags": None, "notes": None, "drivetrainType": None, "pitCanLaunch": None, "pitCanFlower": None, "pitNotes": None, "evidence": {}, "track": []},
            {"teamNumber": 21232, "alliance": "blue", "startSpot": None, "autoLeave": None, "autoPark": None, "autoLaunched": None, "autoTips": None, "teleopLaunched": None, "teleopTips": None, "gardenElements": None, "launchAccuracy": None, "defensePlayed": None, "flowerElements": None, "flowerNectar": None, "endPark": None, "driverSkill": None, "robotSpeed": None, "tags": None, "notes": None, "drivetrainType": None, "pitCanLaunch": None, "pitCanFlower": None, "pitNotes": None, "evidence": {}, "track": []},
        ],
        "notes": "test",
    }

    inbox = report_path.with_suffix(".gemini-result")
    atomic_json(inbox, raw)

    web_queue_local.accept_pending(report_path, json.loads(report_path.read_text()))

    report = json.loads(report_path.read_text())
    assert report["web_job"]["state"] == "VALIDATED"
    assert report["analysis"] is not None
    assert report["analysis"]["matchNumber"] == "Q-1"


def test_accept_pending_invalid_json_marks_invalid(tmp_recordings):
    clip = tmp_recordings / "partido_dddddddddddd.mp4"
    clip.write_bytes(b"fake mp4")
    report_path = clip.with_suffix(".json")
    make_report(report_path)

    web_queue_local.enqueue(report_path, json.loads(report_path.read_text()))
    report = json.loads(report_path.read_text())
    report["web_job"]["token"] = "a" * 48
    web_queue_local.write_state(report_path, report, "READY")

    inbox = report_path.with_suffix(".gemini-result")
    atomic_json(inbox, {"not": "valid"})

    web_queue_local.accept_pending(report_path, json.loads(report_path.read_text()))

    report = json.loads(report_path.read_text())
    assert report["web_job"]["state"] == "INVALID"


def test_prompt_returns_instructions(tmp_recordings):
    clip = tmp_recordings / "partido_eeeeeeeeeeee.mp4"
    clip.write_bytes(b"fake mp4")
    report_path = clip.with_suffix(".json")
    make_report(report_path)

    web_queue_local.enqueue(report_path, json.loads(report_path.read_text()))
    report = json.loads(report_path.read_text())
    report["web_job"]["token"] = "b" * 48
    web_queue_local.write_state(report_path, report, "READY")

    prompt_text = web_queue_local.prompt(report_path, report)
    assert "partido_eeeeeeeeeeee" in prompt_text
    assert "b" * 48 in prompt_text
    assert "120.0" in prompt_text
    assert "JSON Schema" in prompt_text


def test_mark_submitted_moves_to_waiting(tmp_recordings):
    clip = tmp_recordings / "partido_ffffffffffff.mp4"
    clip.write_bytes(b"fake mp4")
    report_path = clip.with_suffix(".json")
    make_report(report_path)

    web_queue_local.enqueue(report_path, json.loads(report_path.read_text()))
    report = json.loads(report_path.read_text())
    report["web_job"]["token"] = "c" * 48
    web_queue_local.write_state(report_path, report, "READY")

    web_queue_local.mark_submitted(report_path)

    report = json.loads(report_path.read_text())
    assert report["web_job"]["state"] == "WAITING"
    assert "deadline" in report["web_job"]


def test_mark_awaiting_user_moves_to_awaiting(tmp_recordings):
    clip = tmp_recordings / "partido_111111111111.mp4"
    clip.write_bytes(b"fake mp4")
    report_path = clip.with_suffix(".json")
    make_report(report_path)

    web_queue_local.enqueue(report_path, json.loads(report_path.read_text()))
    report = json.loads(report_path.read_text())
    report["web_job"]["token"] = "d" * 48
    web_queue_local.write_state(report_path, report, "READY")

    web_queue_local.mark_awaiting_user(report_path)

    report = json.loads(report_path.read_text())
    assert report["web_job"]["state"] == "AWAITING_USER"


def test_store_result_saves_to_inbox(tmp_recordings):
    clip = tmp_recordings / "partido_222222222222.mp4"
    clip.write_bytes(b"fake mp4")
    report_path = clip.with_suffix(".json")
    make_report(report_path)

    web_queue_local.enqueue(report_path, json.loads(report_path.read_text()))
    report = json.loads(report_path.read_text())
    token = "e" * 48
    report["web_job"]["token"] = token
    web_queue_local.write_state(report_path, report, "WAITING")

    raw = {
        "matchId": "partido_222222222222",
        "replyToken": token,
        "scoreboardEvidence": {"matchNumber": [60]},
        "matchNumber": "Q-2",
        "redTeams": [21229, 21230],
        "blueTeams": [21231, 21232],
        "redScore": 100,
        "blueScore": 90,
        "redAutoPoints": 25,
        "redTeleopPoints": 50,
        "redEndgamePoints": 25,
        "blueAutoPoints": 20,
        "blueTeleopPoints": 45,
        "blueEndgamePoints": 25,
        "robots": [
            {"teamNumber": 21229, "alliance": "red", "startSpot": None, "autoLeave": None, "autoPark": None, "autoLaunched": None, "autoTips": None, "teleopLaunched": None, "teleopTips": None, "gardenElements": None, "launchAccuracy": None, "defensePlayed": None, "flowerElements": None, "flowerNectar": None, "endPark": None, "driverSkill": None, "robotSpeed": None, "tags": None, "notes": None, "drivetrainType": None, "pitCanLaunch": None, "pitCanFlower": None, "pitNotes": None, "evidence": {}, "track": []},
            {"teamNumber": 21230, "alliance": "red", "startSpot": None, "autoLeave": None, "autoPark": None, "autoLaunched": None, "autoTips": None, "teleopLaunched": None, "teleopTips": None, "gardenElements": None, "launchAccuracy": None, "defensePlayed": None, "flowerElements": None, "flowerNectar": None, "endPark": None, "driverSkill": None, "robotSpeed": None, "tags": None, "notes": None, "drivetrainType": None, "pitCanLaunch": None, "pitCanFlower": None, "pitNotes": None, "evidence": {}, "track": []},
            {"teamNumber": 21231, "alliance": "blue", "startSpot": None, "autoLeave": None, "autoPark": None, "autoLaunched": None, "autoTips": None, "teleopLaunched": None, "teleopTips": None, "gardenElements": None, "launchAccuracy": None, "defensePlayed": None, "flowerElements": None, "flowerNectar": None, "endPark": None, "driverSkill": None, "robotSpeed": None, "tags": None, "notes": None, "drivetrainType": None, "pitCanLaunch": None, "pitCanFlower": None, "pitNotes": None, "evidence": {}, "track": []},
            {"teamNumber": 21232, "alliance": "blue", "startSpot": None, "autoLeave": None, "autoPark": None, "autoLaunched": None, "autoTips": None, "teleopLaunched": None, "teleopTips": None, "gardenElements": None, "launchAccuracy": None, "defensePlayed": None, "flowerElements": None, "flowerNectar": None, "endPark": None, "driverSkill": None, "robotSpeed": None, "tags": None, "notes": None, "drivetrainType": None, "pitCanLaunch": None, "pitCanFlower": None, "pitNotes": None, "evidence": {}, "track": []},
        ],
        "notes": "test",
    }
    for field in raw["scoreboardEvidence"]:
        raw["scoreboardEvidence"][field] = [60.0]

    web_queue_local.store_result(report_path, raw)

    report = json.loads(report_path.read_text())
    assert report["web_job"]["state"] == "RECEIVED"
    inbox = report_path.with_suffix(".gemini-result")
    assert inbox.is_file()


def test_retry_job_resets_to_queued(tmp_recordings):
    clip = tmp_recordings / "partido_333333333333.mp4"
    clip.write_bytes(b"fake mp4")
    report_path = clip.with_suffix(".json")
    make_report(report_path)

    web_queue_local.enqueue(report_path, json.loads(report_path.read_text()))
    web_queue_local.write_state(report_path, json.loads(report_path.read_text()), "INVALID")

    web_queue_local.retry_job(report_path)

    report = json.loads(report_path.read_text())
    assert report["web_job"]["state"] == "QUEUED"
    assert report["web_job"]["attempts"] == 1  # was 0, retry adds 1
    assert "error" not in report["web_job"]


def test_tick_processes_queued(tmp_recordings):
    clip = tmp_recordings / "partido_444444444444.mp4"
    clip.write_bytes(b"fake mp4")
    report_path = clip.with_suffix(".json")
    make_report(report_path)

    web_queue_local.enqueue(report_path, json.loads(report_path.read_text()))

    web_queue_local.tick()

    report = json.loads(report_path.read_text())
    assert report["web_job"]["state"] == "READY"
    assert report["web_job"]["token"] is not None


def test_hermes_claims_local_video_sequentially(tmp_recordings):
    clip = tmp_recordings / "partido_777777777777.mp4"
    clip.write_bytes(b"fake mp4")
    report_path = clip.with_suffix(".json")
    make_report(report_path)
    web_queue_local.enqueue(report_path, json.loads(report_path.read_text()))
    web_queue_local.tick()

    claimed = web_queue_local.claim_next()
    assert claimed["id"] == clip.stem
    assert claimed["clipPath"] == str(clip.resolve())
    assert "JSON Schema" in claimed["prompt"]
    assert web_queue_local.claim_next() is None
    report = json.loads(report_path.read_text())
    assert report["web_job"]["state"] == "AGENT_WORKING"


def test_hermes_failed_job_returns_to_durable_queue(tmp_recordings):
    clip = tmp_recordings / "partido_888888888888.mp4"
    clip.write_bytes(b"fake mp4")
    report_path = clip.with_suffix(".json")
    make_report(report_path)
    web_queue_local.enqueue(report_path, json.loads(report_path.read_text()))
    web_queue_local.tick()
    claimed = web_queue_local.claim_next()

    web_queue_local.fail_agent_job(report_path, claimed["claimId"], "Gemini UI no disponible")

    report = json.loads(report_path.read_text())
    assert report["web_job"]["state"] == "QUEUED"
    assert report["web_job"]["error"] == "Gemini UI no disponible"
    assert report["web_job"]["agent_failures"] == 1


def test_hermes_completion_correlates_claim_and_result(tmp_recordings):
    clip = tmp_recordings / "partido_999999999999.mp4"
    clip.write_bytes(b"fake mp4")
    report_path = clip.with_suffix(".json")
    make_report(report_path)
    web_queue_local.enqueue(report_path, json.loads(report_path.read_text()))
    web_queue_local.tick()
    claimed = web_queue_local.claim_next()
    report = json.loads(report_path.read_text())
    raw = {"matchId": clip.stem, "replyToken": report["web_job"]["token"]}

    with pytest.raises(ValueError, match="no está reclamado"):
        web_queue_local.complete_agent_job(report_path, "wrong-claim", raw)
    web_queue_local.complete_agent_job(report_path, claimed["claimId"], raw)

    report = json.loads(report_path.read_text())
    assert report["web_job"]["state"] == "RECEIVED"
    assert report_path.with_suffix(".gemini-result").is_file()


def test_hermes_http_bridge_requires_agent_and_requeues_failures(tmp_recordings):
    clip = tmp_recordings / "partido_abababababab.mp4"
    clip.write_bytes(b"fake mp4")
    report_path = clip.with_suffix(".json")
    make_report(report_path)
    web_queue_local.enqueue(report_path, json.loads(report_path.read_text()))
    web_queue_local.tick()
    headers = {"X-Scouting-Agent": "hermes-local-bridge"}
    client = TestClient(app)

    assert client.get("/api/gemini-web-local/agent/next").status_code == 403
    response = client.get("/api/gemini-web-local/agent/next", headers=headers)
    assert response.status_code == 200
    claimed = response.json()["job"]
    assert claimed["clipPath"] == str(clip.resolve())
    failed = client.post(
        f"/api/gemini-web-local/agent/{clip.stem}/fail",
        headers=headers,
        json={"claimId": claimed["claimId"], "error": "Gemini UI no disponible"},
    )
    assert failed.status_code == 202
    assert failed.json()["state"] == "QUEUED"
    report = json.loads(report_path.read_text())
    assert report["web_job"]["state"] == "QUEUED"




def test_snapshot_returns_job_state(tmp_recordings):
    clip = tmp_recordings / "partido_555555555555.mp4"
    clip.write_bytes(b"fake mp4")
    report_path = clip.with_suffix(".json")
    make_report(report_path)

    web_queue_local.enqueue(report_path, json.loads(report_path.read_text()))
    report = json.loads(report_path.read_text())

    snap = web_queue_local.snapshot(report)
    assert snap["state"] == "QUEUED"
    assert snap["attempts"] == 0


def test_is_web_report_detects_local_mode(tmp_recordings):
    clip = tmp_recordings / "partido_666666666666.mp4"
    clip.write_bytes(b"fake mp4")
    report_path = clip.with_suffix(".json")

    local_report = {"analysis_mode": "GEMINI_WEB_LOCAL"}
    atomic_json(report_path, local_report)
    assert web_queue_local.is_web_report(local_report) is True

    drive_report = {"analysis_mode": "GEMINI_WEB_DRIVE"}
    atomic_json(report_path, drive_report)
    assert web_queue_local.is_web_report(drive_report) is False

    legacy_report = {"analysis_stage": "Gemini Web Local: MP4 listo"}
    atomic_json(report_path, legacy_report)
    assert web_queue_local.is_web_report(legacy_report) is True


def test_quality_review_requeues_once_and_keeps_previous_observations(tmp_recordings):
    from integrations.drive_bridge import fictional_result_example, read_json
    path=tmp_recordings/'partido_121212121212.json'
    path.with_suffix('.mp4').write_bytes(b'fake')
    raw=fictional_result_example();raw.update(matchId=path.stem,replyToken='a'*48)
    atomic_json(path,{'analysis_mode':'GEMINI_WEB_LOCAL','clip_duration':160,'analysis':raw,'raw_analysis':raw,'web_job':{'state':'VALIDATED','attempts':0,'created':1,'token':'a'*48}})
    assert web_queue_local.queue_quality_review(path)
    report=read_json(path)
    assert report['raw_analysis']==raw and report['analysis']==raw
    assert report['web_job']['state']=='QUEUED'
    report['web_job']['state']='VALIDATED';atomic_json(path,report)
    assert not web_queue_local.queue_quality_review(path)
