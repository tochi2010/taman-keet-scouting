from datetime import datetime, timezone
from integrations.ftcscout import discover_todays_events
from integrations.nvidia import build_reviewed_analysis

def test_ftcscout_parser_uses_only_stream_links(monkeypatch):
    class Response:
        def __init__(self, text): self.text = text
    class Client:
        def __init__(self, *args, **kwargs): pass
        def get(self, url):
            if url.endswith("/"): return Response('<a href="/events/2026/ABC/matches">Event A</a>')
            return Response('November 21, 2026 <a href="https://example.com/live">live</a>')
    monkeypatch.setattr("integrations.ftcscout.httpx.Client", Client)
    result = discover_todays_events(datetime(2026, 11, 21, tzinfo=timezone.utc))
    assert result[0]["livestream_url"] == "https://example.com/live"


def test_nvidia_review_supplements_null_and_preserves_conflict():
    gemini = {
        "redTeams": [21229], "blueTeams": [3933],
        "robots": [
            {"teamNumber": 21229, "autoLeave": None, "autoLaunched": 3, "evidence": {}},
            {"teamNumber": 3933, "autoLeave": None, "autoLaunched": None, "evidence": {}},
        ],
    }
    review = {"fieldReviews": [
        {"teamNumber": 21229, "field": "autoLeave", "nvidiaValue": True, "verdict": "disagree",
         "confidence": 0.9, "evidenceSeconds": [10], "note": "Cruza la pared"},
        {"teamNumber": 21229, "field": "autoLaunched", "nvidiaValue": 4, "verdict": "disagree",
         "confidence": 0.95, "evidenceSeconds": [12], "note": "Conteo diferente"},
        {"teamNumber": 3933, "field": "autoLaunched", "nvidiaValue": 0, "verdict": "uncertain",
         "confidence": 0.95, "evidenceSeconds": [25], "note": "No se observó"},
    ]}
    reviewed, revisions = build_reviewed_analysis(gemini, review)
    assert reviewed["robots"][0]["autoLeave"] is True
    assert reviewed["robots"][0]["autoLaunched"] == 3
    assert reviewed["robots"][1]["autoLaunched"] is None
    assert gemini["robots"][0]["autoLeave"] is None
    assert len(revisions) == 3
