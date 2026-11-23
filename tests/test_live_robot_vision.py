"""Live robot inference tests do not claim visual accuracy on BIOBUZZ video."""
import time

import cv2
import numpy as np
import pytest

from capture.robot_inference import (
    CentroidTracker, ModelUnavailable, RobotONNXDetector, decode_yolo26,
)
from capture.live_match_vision import LiveMatchVision
from training.train_robot import require_dataset


def test_missing_weights_fails_closed(tmp_path):
    model = RobotONNXDetector(tmp_path/"no-weights.onnx", tmp_path/"no-labels.json")
    assert model.ready is False
    assert model.detect(np.zeros((100, 100, 3), dtype=np.uint8)) == []


def test_only_custom_robot_class_is_detected():
    rows=np.array([[
        [40, 50, 130, 150, .93, 0], # robot
        [165, 170, 220, 220, .97, 1], # person must be skipped
        [40, 50, 130, 150, .1, 0],
    ]], dtype=np.float32)
    result=decode_yolo26(rows,names={0:"robot",1:"person"},
                          ratio=1.0,left=0,top=0,shape=(640,640,3))
    assert len(result)==1
    assert result[0]["class"]=="robot"
    assert result[0]["box"]==[40,50,90,100]
    with pytest.raises(ModelUnavailable):
        decode_yolo26(np.zeros((1,84,8400),dtype=np.float32),
                      names={0:"robot"},ratio=1,left=0,top=0,shape=(640,640,3))


def test_anonymous_tracking_does_not_assign_teams():
    tracker=CentroidTracker()
    first=tracker.update([{"box":[10,10,60,60],"confidence":.9,"class":"robot"}],640,360)
    assert first[0]["team_number"] is None
    follow=tracker.update([{"box":[18,13,60,60],"confidence":.91,"class":"robot"}],640,360)
    assert follow[0]["track_id"] == first[0]["track_id"]
    tracker.reset()
    assert tracker.tracks == {}


def test_no_dataset_cannot_claim_trained_model(tmp_path):
    with pytest.raises(SystemExit,match="No hay dataset"):
        require_dataset(tmp_path/"data.yaml")


def test_live_worker_handles_finished_segment_without_model(tmp_path):
    path=tmp_path/"segment.avi"
    writer=cv2.VideoWriter(str(path),cv2.VideoWriter_fourcc(*"MJPG"),12,(240,160))
    assert writer.isOpened()
    for i in range(24):
        frame=np.zeros((160,240,3),dtype=np.uint8)
        cv2.rectangle(frame,(25+i,52),(65+i,94),(180,180,240),-1)
        writer.write(frame)
    writer.release()
    fake=RobotONNXDetector(tmp_path/"missing.onnx",tmp_path/"missing.json")
    worker=LiveMatchVision(detector=fake)
    try:
        worker.submit(path,100,102,horn=100)
        deadline=time.time()+6
        while time.time()<deadline and worker.snapshot()["frames_processed"]<2:
            time.sleep(.1)
        state=worker.snapshot()
        assert state["frames_processed"]>=2
        assert state["status"]=="PROCESSING_MATCH"
        assert state["detector"]=="MOTION_ONLY"
        assert state["robots_visible"] is None
        assert state["detections"]==[]
        assert worker.frame() is not None
        finished=worker.finish()
        assert finished["active"] is False
        time.sleep(.2)
        assert worker.snapshot()["status"]=="MATCH_FINISHED"
    finally:
        worker.stop()
