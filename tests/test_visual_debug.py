import cv2
import numpy as np
import pytest

from capture.visual_debug import LocalVisualDebugger, ManualFeatureTracker


def synthetic_frame(dx=0, color=(160, 220, 200)):
    rng = np.random.default_rng(3933)
    frame = np.zeros((180, 320, 3), dtype=np.uint8)
    patch = rng.integers(30, 220, size=(70, 75, 3), dtype=np.uint8)
    frame[45:115, 40+dx:115+dx] = patch
    return frame


def test_manual_region_tracking_with_optical_flow():
    tracker = ManualFeatureTracker()
    first = synthetic_frame()
    tr = tracker.mark(first, (40, 45, 75, 70), "3933")
    assert tr.label == "3933"
    tracker.update(first)
    for dx in (2, 4, 6):
        tracker.update(synthetic_frame(dx))
    assert tr.status == "TRACKING"
    assert abs(tr.box[0] - 46) < 4
    assert len(tr.trajectory) >= 3
    assert 0 <= tr.confidence <= 1
    assert tr.label == "3933"  # Manual label remains manual.


def test_camera_cut_invalidates_tracks():
    tracker = ManualFeatureTracker()
    f = synthetic_frame()
    tr = tracker.mark(f, (40,45,75,70), "3933")
    tracker.update(f)
    tracker.update(np.zeros_like(f), camera_cut=True)
    assert tr.status == "LOST_CAMERA_CUT"
    assert tr.confidence == 0


def test_invalid_manual_region_rejected():
    tr = ManualFeatureTracker()
    with pytest.raises(ValueError):
        tr.mark(synthetic_frame(), (4, 4, 5, 5), "x")


def test_visual_debug_no_false_robot_identification(tmp_path):
    debugger = LocalVisualDebugger(config_file=tmp_path / "uncalibrated.json")
    annotated, stats = debugger.process(synthetic_frame())
    assert annotated.shape == synthetic_frame().shape
    assert stats["manual_regions"] == 0
    assert stats["regions_tracking"] == 0
    assert stats["hive_counts"]["red"] is None
    assert stats["hive_counts"]["blue"] is None
    assert stats["frames"] == 1
