from pathlib import Path
import pytest
from fastapi.testclient import TestClient
from backend.app import app
from backend.config import settings

client=TestClient(app)

@pytest.fixture(autouse=True)
def isolated_data(tmp_path, monkeypatch):
    for directory in ("recordings", "exports"):
        path = tmp_path / directory
        path.mkdir()
        monkeypatch.setattr(settings, f"{directory}_dir", str(path))
    monkeypatch.setattr(settings, "database_url", f"sqlite:///{tmp_path / 'test.db'}")
    with TestClient(app):
        yield

def test_health_and_status():
    assert client.get("/api/health").json()["ok"] is True
    assert client.get("/api/status").status_code == 200

def test_match_observation_review_and_export():
    match=client.post("/api/matches",json={"match_number":"1","red_1":3933,"red_2":1234,"blue_1":5678,"blue_2":9012}).json()
    obs=client.post(f"/api/matches/{match['id']}/observations",json={"team_number":3933,"position":"RED_1","action_type":"HIVE_TIP","value":2,"phase":"AUTONOMOUS","confidence":.8}).json()
    assert obs["status"]=="needs_review"
    resolved=client.post(f"/api/reviews/{obs['id']}/resolve",json={"decision":"approved"}).json()
    assert resolved["status"]=="confirmed"
    out=client.post("/api/exports").json()
    assert Path(out["json"]).exists()
    assert Path(out["csv"]).exists()

def test_analyze_match_without_recording_is_explicitly_limited():
    match=client.post("/api/matches",json={"match_number":"2"}).json()
    result=client.post(f"/api/matches/{match['id']}/analyze").json()
    assert result["metadata"]["backend"] == "metadata-only"
    assert result["status"] == "NEEDS_REVIEW"
