import pytest

import json

import cv2
import numpy as np

from capture.local_vision import HiveState, _phase, analyze_clip


@pytest.fixture(autouse=True)
def legacy_mode(monkeypatch):
    from backend.config import settings
    monkeypatch.setattr(settings, "analysis_mode", "LOCAL_ONLY")


def test_state_machine_counts_only_confirmed_transitions():
    h = HiveState(stable_frames=2)
    assert [h.push(x) for x in ["A", "A", "A", None, "B", "B", "B", "A", "A"]] == [
        False, False, False, False, False, True, False, False, True,
    ]
    assert h.stable == "A"
    h.reset()
    assert h.push("B") is False
    assert h.push("B") is False


def test_missing_calibration_returns_unknown_not_zero(tmp_path):
    result = analyze_clip(tmp_path / "missing.mp4", config_file=tmp_path / "no-config.json")
    assert result["status"] == "CALIBRATION_REQUIRED"
    assert result["hive_counts_observed"]["red"] is None
    assert result["events"] == []


def test_phase_boundaries():
    assert _phase(15, 0) == "AUTO"
    assert _phase(33, 0) == "TRANSITION"
    assert _phase(50, 0) == "TELEOP"
    assert _phase(105, 0) == "ENDGAME"
    assert _phase(160, 0) == "AFTER_MATCH"
    assert _phase(5, None) is None


def test_synthetic_hive_tip_requires_two_stable_visible_states(tmp_path):
    video_path = tmp_path / "sample.avi"
    writer = cv2.VideoWriter(str(video_path), cv2.VideoWriter_fourcc(*"MJPG"), 10, (160, 120))
    assert writer.isOpened()
    rng = np.random.default_rng(22)
    a = rng.integers(30, 220, size=(100, 120, 3), dtype=np.uint8)
    b = rng.integers(30, 220, size=(100, 120, 3), dtype=np.uint8)
    # Keep background constant so the detector does not mistake changes of HIVE for camera cuts.
    def frame(patch):
        result = np.zeros((120, 160, 3), dtype=np.uint8)
        result[10:110, 20:140] = patch
        return result
    for patch in [a] * 18 + [b] * 18 + [b] * 12:
        writer.write(frame(patch))
    writer.release()
    template_dir = tmp_path / "hive_templates"
    template_dir.mkdir()
    cv2.imwrite(str(template_dir / "red_A.png"), a)
    cv2.imwrite(str(template_dir / "red_B.png"), b)
    config = {
        "hives": {"red": {"roi": [0.125, 1/12, 0.875, 11/12],
                          "state_a": "hive_templates/red_A.png", "state_b": "hive_templates/red_B.png"}},
        "min_similarity": 0.65, "min_margin": 0.10, "scene_cut_threshold": 1.0,
        "stable_frames": 2, "auto_start_seconds": 0,
    }
    path = tmp_path / "calibration.json"
    path.write_text(json.dumps(config), encoding="utf-8")
    result = analyze_clip(video_path, path, sample_fps=5)
    assert result["status"] == "NEEDS_REVIEW"  # La alianza azul no fue calibrada
    assert len(result["events"]) == 1
    assert result["events"][0]["team_number"] is None
    assert result["events"][0]["status"] == "needs_review"
    assert result["hive_counts_observed"]["red"]["AUTO"] == 1
    assert result["hive_counts_observed"]["blue"] is None
