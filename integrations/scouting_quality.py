"""Evidence-first completeness checks and targeted Gemini review feedback."""
from collections import Counter
import math

PROMPT_VERSION = '2026-12-15-evidence-review-v2'
MAX_REPAIR_ROUNDS = 3


def unresolved_paths(raw):
    from integrations.drive_bridge import SCOREBOARD_FIELDS, result_schema
    paths = [f'/{field}' for field in SCOREBOARD_FIELDS if raw.get(field) is None]
    fields = result_schema()['properties']['robots']['items']['properties']
    for index, robot in enumerate(raw.get('robots') or []):
        if not isinstance(robot, dict):
            continue
        paths.extend(f'/robots/{index}/{field}' for field in fields
                     if field not in {'teamNumber', 'alliance', 'evidence'} and robot.get(field) is None)
    return paths


def quality_report(raw, duration, *, require_audit=True):
    pending = unresolved_paths(raw)
    audit = raw.get('reviewAudit') or {}
    reasons = {item.get('path'): item for item in audit.get('unresolved', []) if isinstance(item, dict)}
    issues = []
    if len(reasons) != len(audit.get('unresolved', [])):
        issues.append('reviewAudit contiene rutas duplicadas; deja una causa por dato sin confirmar.')
    if require_audit and not audit:
        issues.append('Falta reviewAudit: documenta las revisiones y cada valor que siga null.')
    for path in pending:
        item = reasons.get(path, {})
        stamps = item.get('reviewedSeconds', [])
        valid = (isinstance(item.get('reason'), str) and len(item['reason'].strip()) >= 12
                 and isinstance(stamps, list) and bool(stamps)
                 and all(type(t) in (int, float) and math.isfinite(t) and 0 <= t <= duration for t in stamps))
        if require_audit and not valid:
            issues.append(f'{path}: vuelve a revisar y completa el dato con evidencia, o explica por qué no es observable y en qué segundos lo comprobaste.')
    known = set(pending)
    for path in reasons:
        if path not in known:
            issues.append(f'{path}: reviewAudit no coincide con un valor null actual; actualiza la auditoría.')
    if audit and not audit.get('reviewedPhases') == ['AUTO', 'TELEOP', 'ENDGAME', 'SCOREBOARD', 'PIT']:
        issues.append('Completa reviewedPhases en el orden AUTO, TELEOP, ENDGAME, SCOREBOARD, PIT tras revisar esas fases.')
    return {'promptVersion': PROMPT_VERSION,
            'status': 'NEEDS_REVIEW' if issues else 'LIMITED_BY_VIDEO' if pending else 'COMPLETE',
            'unresolvedCount': len(pending), 'unresolvedPaths': pending,
            'issues': issues, 'documentedLimitations': len(pending) - sum(path not in reasons for path in pending)}


def feedback(raw, match_id, token, duration):
    from integrations.drive_bridge import validate_result
    try:
        validate_result(raw, match_id, token, duration)
    except (ValueError, TypeError, KeyError) as exc:
        return ['Corrige el resultado rechazado: '+str(exc)], None
    quality = quality_report(raw, duration)
    return quality['issues'], quality


def repair_prompt(issues, round_number):
    return ('REVISIÓN CORRECTIVA '+str(round_number)+'. El MP4 sigue adjunto en esta conversación. '
            'Reproduce otra vez los intervalos relevantes; no cambies un null por una suposición. '
            'Resuelve todos los puntos siguientes y vuelve a comprobar cada campo de los cuatro robots. '
            'Conserva matchId y replyToken. Devuelve otra vez UN objeto JSON COMPLETO, sin Markdown ni archivos, '
            'incluyendo reviewAudit actualizado. No envíes solo diferencias. '
            'Si la imagen no permite resolver un dato, conserva null y documenta esa limitación concreta.\n'
            + '\n'.join('- '+issue for issue in issues))


class ReviewBlocked(ValueError):
    pass


def review_until_done(initial, request_revision, match_id, token, duration, max_rounds=MAX_REPAIR_ROUNDS):
    """Recheck actual replies; retain the best valid result if a correction breaks JSON."""
    candidate = initial
    best = None
    last_issues = []
    for round_number in range(max_rounds + 1):
        issues, quality = feedback(candidate, match_id, token, duration)
        last_issues = issues
        if quality is not None:
            score = (len(issues), quality['unresolvedCount'])
            if best is None or score < best[0]:
                best = (score, candidate, quality)
            if not issues:
                return candidate, quality, round_number
        if round_number == max_rounds:
            break
        try:
            candidate = request_revision(repair_prompt(issues, round_number + 1), round_number + 1)
        except TimeoutError:
            if best is None:
                raise ReviewBlocked('Gemini no respondió a la corrección y no hay un resultado verificable')
            quality = dict(best[2], status='NEEDS_REVIEW', issues=[*best[2]['issues'], 'Gemini no terminó la pasada correctiva dentro del plazo; se conserva la última versión válida.'])
            return best[1], quality, round_number + 1
    if best is not None:
        return best[1], best[2], max_rounds
    raise ReviewBlocked('No se obtuvo un informe verificable: '+'; '.join(last_issues)[:1000])
