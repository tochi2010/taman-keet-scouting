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
