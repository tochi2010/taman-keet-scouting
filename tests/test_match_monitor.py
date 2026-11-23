import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from backend.app import app
from backend.config import settings
from backend.match_monitor import build_match_monitor


@pytest.fixture
def report_path(tmp_path, monkeypatch):
    recordings = tmp_path / "recordings"
    recordings.mkdir()
    monkeypatch.setattr(settings, "recordings_dir", str(recordings))
    monkeypatch.setattr(settings, "database_url", f"sqlite:///{tmp_path / 'test.db'}")
    return recordings / "partido_aaaaaaaaaaaa.json"


def test_unverified_match_never_fabricates_score_or_tip_attribution(tmp_path):
    report = {
        "status": "ANALYZING",
        "analysis_stage": "Visión local",
        "local_vision_progress": {"state": "RUNNING", "second": 12.5, "duration": 150.0, "sampled_frames": 78},
        "local_vision": {"events": [{"type": "HIVE_TIP", "alliance": "red",
                                     "second": 12, "team_number": None,
                                     "status": "needs_review"}]},
    }
    parsed = build_match_monitor("partido_aaaaaaaaaaaa", report, tmp_path / "missing.mp4")
    assert parsed["status"] == "ANALYZING"
    assert parsed["scores"]["red"]["value"] is None
    assert parsed["scores"]["blue"]["value"] is None
    assert parsed["localVision"]["events"][0]["team_number"] is None
    assert parsed["steps"][1]["status"] == "active"
    assert not parsed["videoAvailable"]
    assert parsed["localVision"]["progress"]["second"] == 12.5


def test_each_match_monitor_has_own_video_and_progress(report_path):
    report_path.write_text(json.dumps({
        "status": "NEEDS_REVIEW",
        "analysis_stage": "Completado",
        "source": "https://www.twitch.tv/example",
        "start_seconds": 40, "results_seconds": 199,
        "analysis": {
            "matchNumber": 12, "redTeams": [3933, 22],
            "blueTeams": [123, 456], "redScore": 99, "blueScore": None,
        },
        "local_vision": {
            "status": "OBSERVATIONS_READY", "hive_counts_observed": {
                "red": {"AUTO": 1, "TELEOP": 2}, "blue": None
            }, "events": [{"type": "HIVE_TIP", "alliance": "red",
                           "second": 10, "team_number": None,
                           "status": "needs_review"}],
        },
        "nvidia_review": {"status": "COMPLETED"},
        "pending_fields": ["3933 · autoLaunched"],
    }), encoding="utf-8")
    clip = report_path.with_suffix(".mp4")
    clip.write_bytes(b"fake-video-contents-for-range-support")
    with TestClient(app) as client:
        response = client.get("/api/streams/reports/partido_aaaaaaaaaaaa/monitor")
        assert response.status_code == 200
        data = response.json()
        assert data["matchNumber"] == 12
        assert data["videoAvailable"] is True
        assert data["scores"]["red"] == {"value": 99, "source": "AI pendiente de verificación"}
        assert data["scores"]["blue"]["value"] is None
        assert data["localVision"]["hiveCounts"]["blue"] is None
        assert data["pendingFields"] == ["3933 · autoLaunched"]
        assert data["steps"][-1]["status"] == "attention"
        video = client.get("/api/streams/reports/partido_aaaaaaaaaaaa/video", headers={"Range": "bytes=0-3"})
        assert video.status_code == 206
        assert video.content == b"fake"


def test_invalid_report_identifiers_rejected(report_path):
    with TestClient(app) as client:
        assert client.get("/api/streams/reports/not-a-report/monitor").status_code == 404
        assert client.get("/api/streams/reports/partido_aaaaaaaaaaaa/monitor").status_code == 404
        assert client.get("/api/streams/reports/partido_aaaaaaaaaaaa/video").status_code == 404
        assert client.get("/api/streams/reports/partido_aaaaaaaaaaaa/processed-frame").status_code == 404


def test_official_score_is_labeled_official(tmp_path):
    result = build_match_monitor("partido_aaaaaaaaaaaa", {
        "analysis": {"redScore": 50},
        "official_review": {"alliances": {"red": {"finalScore": 70}}},
    }, tmp_path / "missing.mp4")
    assert result["scores"]["red"] == {"value": 70, "source": "official"}
