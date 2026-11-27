"""Files used by the manual Gemini Web importers."""

import json
import os
import re
import sqlite3
from contextlib import closing

from jsonschema import Draft202012Validator

from integrations.drive_bridge import ID, MAX_RESULT_BYTES, atomic_json, read_json, reject_nonfinite, result_schema

FENCE_END = r"```(?:\s*\[cite:\s*\d+(?:\s*,\s*\d+)*\])*"


def completed_clips(recordings):
    clips = []
    for clip in recordings.glob("partido_*.mp4"):
        if not ID.fullmatch(clip.stem) or not clip.with_suffix(".json").is_file():
            continue
        try:
            stat = clip.stat()
        except OSError:
            continue
        if stat.st_size:
            clips.append((clip, stat))
    return sorted(clips, key=lambda item: (item[1].st_mtime_ns, item[0].name))


def numbered_video(clip, number, directory):
    directory.mkdir(exist_ok=True)
    target = directory / f"{number}.mp4"
    try:
        os.link(clip, target)
    except FileExistsError:
        if not target.samefile(clip):
            raise ValueError(f"Ya existe un video distinto en {target}.")
    return target


def number_clips(recordings, clips):
    if not clips:
        return {}, set()
    with closing(sqlite3.connect(recordings / "orden-manual.sqlite3")) as conn, conn:
        conn.execute(
            "CREATE TABLE IF NOT EXISTS clips (number INTEGER PRIMARY KEY, match_id TEXT UNIQUE NOT NULL)"
        )
        conn.execute("CREATE TABLE IF NOT EXISTS sent (match_id TEXT PRIMARY KEY)")
        numbers = {match_id: number for number, match_id in conn.execute("SELECT number, match_id FROM clips")}
        missing = [(clip.stem,) for clip in clips if clip.stem not in numbers]
        if missing:
            conn.executemany("INSERT OR IGNORE INTO clips(match_id) VALUES (?)", missing)
            numbers = {match_id: number for number, match_id in conn.execute("SELECT number, match_id FROM clips")}
        return numbers, {match_id for (match_id,) in conn.execute("SELECT match_id FROM sent")}


def mark_sent(recordings, match_id, sent):
    with closing(sqlite3.connect(recordings / "orden-manual.sqlite3")) as conn, conn:
        if sent:
            conn.execute("INSERT OR IGNORE INTO sent(match_id) VALUES (?)", (match_id,))
        else:
            conn.execute("DELETE FROM sent WHERE match_id = ?", (match_id,))


def decode_gemini_result(body):
    if len(body) > MAX_RESULT_BYTES:
        raise ValueError("El resultado supera el límite de 2 MB.")
    try:
        encoding = "utf-16" if body.startswith((b"\xff\xfe", b"\xfe\xff")) else "utf-8-sig"
        text = body.decode(encoding).strip()
        block = re.fullmatch(r"```(?:json)?[ \t]*\r?\n(.*?)\r?\n" + FENCE_END, text, re.IGNORECASE | re.DOTALL)
        if block:
            text = block[1]
        try:
            result = json.loads(text, parse_constant=reject_nonfinite)
        except json.JSONDecodeError as exc:
            # Gemini can append a closing fence and citations outside its JSON.
            if not re.fullmatch(FENCE_END, text[exc.pos:].strip(), re.IGNORECASE):
                raise
            result = json.loads(text[:exc.pos], parse_constant=reject_nonfinite)
    except json.JSONDecodeError as exc:
        raise ValueError(f"JSON incompleto o inválido en línea {exc.lineno}, columna {exc.colno}. Copia la respuesta completa de Gemini.") from exc
    except (UnicodeError, RecursionError) as exc:
        raise ValueError("El archivo debe contener un objeto JSON en texto UTF-8 o UTF-16.") from exc
    if not isinstance(result, dict):
        raise ValueError("El resultado debe contener un único objeto JSON.")
    match_id = result.get("matchId")
    if not isinstance(match_id, str) or not ID.fullmatch(match_id):
        raise ValueError("El JSON no trae un matchId válido. Usa el prompt del MP4 correspondiente.")
    return match_id, json.dumps(result, ensure_ascii=True, allow_nan=False).encode("utf-8")


def team_parts_folder(recordings, match_id):
    return recordings / "resultados-por-equipo" / match_id


def saved_team_parts(recordings, match_id, token):
    parts = {}
    for path in team_parts_folder(recordings, match_id).glob("*.json"):
        try:
            part = read_json(path)
            team = part["robots"][0]["teamNumber"]
            if type(team) is int and part["matchId"] == match_id and part["replyToken"] == token:
                parts[team] = part
        except (OSError, ValueError, KeyError, IndexError, TypeError):
            continue
    return parts


def shared_match_data(part):
    return {key: value for key, value in part.items() if key != "robots"}


def stage_team_part(recordings, match_id, token, part):
    if not token or part.get("replyToken") != token:
        raise ValueError("El replyToken no corresponde al prompt de este MP4.")
    error = next(Draft202012Validator(result_schema()).iter_errors(part), None)
    if error:
        field = ".".join(map(str, error.absolute_path)) or "raíz del JSON"
        raise ValueError(f"El archivo de equipo no cumple el esquema en {field}.")
    red, blue = part["redTeams"], part["blueTeams"]
    if (not red or not blue or len(red) != 2 or len(blue) != 2
            or any(type(team) is not int or team < 1 for team in red + blue)
            or len(set(red + blue)) != 4):
        raise ValueError("Cada archivo debe identificar los mismos cuatro equipos del marcador.")
    robot = part["robots"][0]
    team = robot["teamNumber"]
    alliance = robot["alliance"]
    if type(team) is not int or (alliance == "red" and team not in red) or (
        alliance == "blue" and team not in blue
    ) or alliance not in {"red", "blue"}:
        raise ValueError("El equipo del archivo no coincide con su alianza en el marcador.")
    folder = team_parts_folder(recordings, match_id)
    folder.mkdir(parents=True, exist_ok=True)
    atomic_json(folder / f"{team}.json", part)


def assemble_team_parts(parts):
    if not parts:
        return None, []
    groups = {}
    for team, part in parts.items():
        common = shared_match_data(part)
        # Teams, scores and notes must agree. Different frames can support the same scoreboard.
        common.pop("scoreboardEvidence", None)
        key = json.dumps(common, sort_keys=True)
        groups.setdefault(key, {})[team] = part
    complete = [group for group in groups.values() if len(group) == 4]
    if len(groups) > 1 and len(complete) != 1:
        raise ValueError("Los archivos discrepan en el marcador, las alianzas o las notas generales. Reimporta los cuatro archivos con esos datos idénticos.")
    group = complete[0] if complete else parts
    common = shared_match_data(next(iter(group.values())))
    expected = common["redTeams"] + common["blueTeams"]
    missing = [team for team in expected if team not in group]
    if missing:
        return None, missing
    evidence = {}
    for part in group.values():
        for field, stamps in part["scoreboardEvidence"].items():
            evidence.setdefault(field, set()).update(stamps)
    result = {
        **common,
        "scoreboardEvidence": {field: sorted(stamps) for field, stamps in evidence.items()},
        "robots": [group[team]["robots"][0] for team in expected],
    }
    payload = json.dumps(result, ensure_ascii=True, allow_nan=False).encode("utf-8")
    if len(payload) > MAX_RESULT_BYTES:
        raise ValueError("El resultado reunido supera el límite de 2 MB.")
    return payload, []
