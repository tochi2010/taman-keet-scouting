import pytest

import json

import httpx

from capture.signal_scout import reviewable_analysis
from capture import signal_scout
from integrations import gemini


@pytest.fixture(autouse=True)
def legacy_mode(monkeypatch):
    from backend.config import settings
    monkeypatch.setattr(settings, "analysis_mode", "LOCAL_ONLY")


def test_continuous_counts_keep_unverified_totals_null(tmp_path, monkeypatch):
    monkeypatch.setattr(signal_scout, "COUNT_WINDOWS", (("Auto", 0, 30, ("autoLaunched",)),))
    monkeypatch.setattr(signal_scout, "WINDOW_COUNTS", {"autoLaunched"})
    monkeypatch.setattr(signal_scout, "ffmpeg", lambda *args: None)
    replies = iter([
        {"robots": [{"teamNumber": 4443, "alliance": "red", "autoLaunched": 1,
                     "evidence": {"autoLaunched": [5]}}]},
        {"robots": [{"teamNumber": 4443, "alliance": "red", "autoLaunched": 1,
                     "evidence": {"autoLaunched": [0.5]}}]},
    ])

    def analyze(*args, fps, **kwargs):
        assert fps == 5
        return next(replies)

    monkeypatch.setattr(signal_scout, "analyze_match_clip", analyze)
    rows = {4443: {"autoLaunched": 10, "evidence": {"autoLaunched": [5]}}}
    passes = signal_scout.review_count_windows(
        tmp_path / "clip.mp4", 32, 1, {4443: "red"}, rows, lambda _: None, None,
    )
    assert [(record["start"], record["end"]) for record in passes] == [(1, 16), (16, 31)]
    assert rows[4443]["autoLaunched"] is None
    assert rows[4443]["count_coverage"]["autoLaunched"] == {"reviewed": 1, "required": 2, "observed": 1}
    monkeypatch.setattr(signal_scout, "analyze_match_clip", lambda *args, **kwargs: {
        "robots": [{"teamNumber": 4443, "alliance": "red", "autoLaunched": 2,
                    "evidence": {"autoLaunched": [3, 5]}}],
    })
    newer = signal_scout.review_count_windows(
        tmp_path / "clip.mp4", 32, 1, {4443: "red"}, rows, lambda _: None, None, passes,
    )
    assert newer[0]["reused"]
    assert rows[4443]["autoLaunched"] == 3


def test_video_provider_falls_back_after_gemini_failure(monkeypatch):
    def unavailable(*args, **kwargs):
        raise RuntimeError("HTTP 429")

    monkeypatch.setattr(signal_scout, "analyze_match_clip", unavailable)
    monkeypatch.setattr(signal_scout, "analyze_video", lambda *args, **kwargs: {"model": "nim", "robots": []})
    assert signal_scout.analyze_with_fallback("video.mp4", focus="", fields=(), roster={})["model"] == "nim"


def test_pending_report_retries_until_complete(tmp_path, monkeypatch):
    clip = tmp_path / "match.mp4"
    clip.touch()
    report = clip.with_suffix(".json")
    queued, timers = [], []

    class Executor:
        def submit(self, callback):
            queued.append(callback)

    class Timer:
        def __init__(self, delay, callback):
            self.delay, self.callback = delay, callback

        def start(self):
            timers.append(self)

    def analyze(clip, report, result, log):
        result["status"] = "NEEDS_REVIEW"
        result["analysis"] = {"matchNumber": 4}
        signal_scout.save_report(report, result)

    pending = iter([["4443 · autoLaunched"], []])
    monkeypatch.setattr(signal_scout, "ANALYSIS_EXECUTOR", Executor())
    monkeypatch.setattr(signal_scout.threading, "Timer", Timer)
    monkeypatch.setattr(signal_scout, "submit_clip", analyze)
    monkeypatch.setattr(signal_scout, "missing_match_fields", lambda _: next(pending))
    assert signal_scout.schedule_clip(clip, report, {}, print)
    queued.pop()()
    waiting = json.loads(report.read_text(encoding="utf-8"))
    assert waiting["pending_fields"] == ["4443 · autoLaunched"]
    assert waiting["retry_at"] > 0 and timers[0].delay == 60
    assert not signal_scout.schedule_clip(clip, report, waiting, print)
    timers.pop().callback()
    queued.pop()()
    done = json.loads(report.read_text(encoding="utf-8"))
    assert not done["pending_fields"] and "retry_at" not in done


def test_review_requires_field_specific_evidence_inside_clip():
    raw = {"robots": [{
        "teamNumber": 21229,
        "autoPark": False,
        "autoTips": 0,
        "teleopLaunched": 15,
        "endPark": True,
        "evidence": {"field": [15], "autoPark": [30], "autoTips": [30], "endPark": [230]},
    }]}
    row = reviewable_analysis(raw, 168)["robots"][0]
    assert row["autoPark"] is False
    assert type(row["autoTips"]) is int and row["autoTips"] == 0
    assert row["teleopLaunched"] is None and row["endPark"] is None
    assert raw["robots"][0]["teleopLaunched"] == 15


def test_clip_uses_next_model_after_unexpected_json_shape(tmp_path, monkeypatch):
    clip = tmp_path / "match.mp4"
    clip.write_bytes(b"video")
    monkeypatch.setattr(gemini.settings, "gemini_api_key", "test")
    replies = iter([[{"matchNumber": "9"}], {"matchNumber": "9", "robots": [], "blueScore": 0}])

    def respond(url, *, headers, json, timeout):
        assert json["generationConfig"]["responseSchema"]["type"] == "OBJECT"
        return httpx.Response(200, json={"candidates": [{
            "finishReason": "STOP",
            "content": {"parts": [{"text": encode(next(replies))}]},
        }]})

    encode = json.dumps
    monkeypatch.setattr(gemini.httpx, "post", respond)
    result = gemini.analyze_match_clip(clip)
    assert result["model"] == gemini.MODELS[1]
    assert result["blueScore"] == 0
