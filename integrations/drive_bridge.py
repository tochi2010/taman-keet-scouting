"""File exchange only: Gemini task and Gmail trigger must be configured separately."""
import argparse
import json
import os
import re
import secrets
import shutil
from pathlib import Path

ID = re.compile(r"partido_[0-9a-f]{12}")

def folder(root, name):
    path = Path(root) / name
    path.mkdir(parents=True, exist_ok=True)
    return path

def atomic_json(path, value):
    tmp = path.with_name(path.name + "." + secrets.token_hex(8) + ".tmp")
    try:
        tmp.write_text(json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False), encoding="utf-8")
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)

def publish(root, clip):
    clip = Path(clip)
    if not ID.fullmatch(clip.stem) or clip.suffix.lower() != ".mp4" or not clip.is_file() or not clip.stat().st_size:
        raise ValueError("Invalid completed match clip")
    pending = folder(root, "01_Pendientes")
    request = pending / (clip.stem + ".request.json")
    if request.exists():
        return json.loads(request.read_text(encoding="utf-8"))
    dest = pending / clip.name
    tmp = dest.with_suffix(".partial")
    shutil.copyfile(clip, tmp)
    os.replace(tmp, dest)
    data = {"matchId": clip.stem, "replyToken": secrets.token_hex(24), "video": clip.name}
    atomic_json(request, data)
    return data

def read_result(root, match_id, duration):
    from capture.signal_scout import valid_roster, reviewable_analysis
    if not ID.fullmatch(match_id):
        raise ValueError("Invalid match ID")
    request = json.loads((folder(root, "01_Pendientes") / (match_id + ".request.json")).read_text(encoding="utf-8"))
    raw = json.loads((folder(root, "03_Resultados_JSON") / (match_id + ".json")).read_text(encoding="utf-8"))
    if raw.get("matchId") != match_id or raw.get("replyToken") != request["replyToken"]:
        raise ValueError("Result does not match request")
    if not valid_roster(raw):
        raise ValueError("Invalid roster")
    expected = {team: side for side in ("red", "blue") for team in raw[side + "Teams"]}
    robots = raw.get("robots")
    if not isinstance(robots, list) or len(robots) != 4 or any(not isinstance(r, dict) or type(r.get("teamNumber")) is not int for r in robots):
        raise ValueError("Invalid robot list")
    if {r["teamNumber"]: r.get("alliance") for r in robots} != expected:
        raise ValueError("Robot roster mismatch")
    for side in ("red", "blue"):
        score = raw.get(side + "Score")
        if score is not None and (type(score) is not int or score < 0):
            raise ValueError("Invalid score")
    sanitized = reviewable_analysis(raw, duration)
    sanitized["model"] = "gemini-web-unverified"
    return raw, sanitized

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", required=True)
    sub = parser.add_subparsers(dest="command", required=True)
    pub = sub.add_parser("publish")
    pub.add_argument("clip")
    read = sub.add_parser("validate")
    read.add_argument("match_id")
    read.add_argument("--duration", type=float, required=True)
    args = parser.parse_args()
    if args.command == "publish":
        data = publish(args.root, args.clip)
        print(json.dumps({"matchId": data["matchId"], "video": data["video"]}))
    else:
        if not 0 < args.duration < float("inf"):
            parser.error("duration must be positive and finite")
        _, sanitized = read_result(args.root, args.match_id, args.duration)
        print(json.dumps(sanitized, ensure_ascii=False, allow_nan=False))

if __name__ == "__main__":
    main()
