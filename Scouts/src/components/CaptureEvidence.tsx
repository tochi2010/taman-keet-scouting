import type { MatchEntry } from '../lib/db'

export function CaptureEvidence({ match }: { match: MatchEntry }) {
  const c = match.capture
  if (!c) return null
  const robot = c.robot
  const evidence = robot.evidence as Record<string, number[]> | undefined
  const coverage = robot.count_coverage as Record<string, { reviewed: number; required: number; observed: number | null }> | undefined
  return <section className="mt-3 rounded-xl border border-n33 bg-n27 p-3">
    <h2 className="font-bold">Informe automático completo</h2>
    <p className="mt-1 text-xs text-n75">{c.status} · actualizado {new Date(c.updatedAt).toLocaleString()} · Los puntos de alianza no son puntos individuales del robot.</p>
    {c.qualityReview && <p className="mt-2 font-semibold">Revisión: {c.qualityReview.status} · {c.qualityReview.unresolvedCount} campos sin confirmar</p>}
    {c.reviewAudit != null && <details className="mt-2"><summary className="cursor-pointer font-semibold">Motivos de los datos sin confirmar y fases revisadas</summary><pre className="mt-2 max-h-80 overflow-auto whitespace-pre-wrap text-xs">{JSON.stringify(c.reviewAudit, null, 2)}</pre></details>}
    <p className="mt-2">Puntos observados de la alianza: Auto {c.allianceAutoPoints ?? 'Sin verificar'} · TeleOp {c.allianceTeleopPoints ?? 'Sin verificar'} · Endgame {c.allianceEndgamePoints ?? 'Sin verificar'}</p>
    {coverage && Object.keys(coverage).length > 0 && <details className="mt-2"><summary className="cursor-pointer font-semibold">Cobertura de los conteos</summary>{Object.entries(coverage).map(([field, v]) => <p key={field}>{field}: {v.reviewed}/{v.required} tramos · observado {v.observed ?? 'Sin verificar'}</p>)}</details>}
    {evidence && <details className="mt-2"><summary className="cursor-pointer font-semibold">Evidencias por campo</summary>{Object.entries(evidence).map(([field, seconds]) => <p key={field}>{field}: {seconds.length ? seconds.map(s => s+' s').join(', ') : 'Sin evidencia'}</p>)}</details>}
    <details className="mt-2"><summary className="cursor-pointer font-semibold">Todos los datos originales del robot</summary><pre className="mt-2 max-h-80 overflow-auto whitespace-pre-wrap break-all text-xs">{JSON.stringify(robot, null, 2)}</pre></details>
    {c.scoreboardEvidence != null && <details className="mt-2"><summary className="cursor-pointer font-semibold">Evidencia del marcador</summary><pre className="mt-2 max-h-64 overflow-auto whitespace-pre-wrap text-xs">{JSON.stringify(c.scoreboardEvidence, null, 2)}</pre></details>}
    {c.officialReview != null && <details className="mt-2"><summary className="cursor-pointer font-semibold">Contraste con datos oficiales</summary><pre className="mt-2 max-h-64 overflow-auto whitespace-pre-wrap text-xs">{JSON.stringify(c.officialReview, null, 2)}</pre></details>}
    <a className="mt-3 inline-block font-semibold underline" href={(import.meta.env.VITE_SCOUT_API ?? '/ai-api')+'/api/streams/reports/'+encodeURIComponent(c.matchId)+'/video'} target="_blank" rel="noreferrer">Abrir clip del partido</a>
    {c.sourceUrl && <a className="ml-3 inline-block underline" href={c.sourceUrl} target="_blank" rel="noreferrer">Ver transmisión original</a>}
  </section>
}
