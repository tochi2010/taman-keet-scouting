import { CaptureEvidence } from './CaptureEvidence'
import { biobuzzConfig } from '../data/biobuzzConfig'
import { openTeam } from '../lib/autonomous'
import { lazy, Suspense, useRef, useState } from 'react'
import { useScoutStore } from '../store/useScoutStore'
import { useSyncStore } from '../store/useSyncStore'
import { useEventStore } from '../store/useEventStore'
import { usePitStore } from '../store/usePitStore'
import {
  ArrowsLeftRightIcon,
  ClipboardTextIcon,
  CopyIcon,
  DownloadSimpleIcon,
  FileCsvIcon,
  QrCodeIcon,
  ScanIcon,
  TrashIcon,
  UploadSimpleIcon,
  type Icon,
} from '@phosphor-icons/react'
import { validateMatchEntry, type MatchEntry } from '../lib/db'
import { compressMatch } from '../lib/qr'
import { QrCode } from './QrCode'
import { ScoutingSchedule } from './ScoutingSchedule'
import { importAiMatches, importCaptureReports, scanGeminiInbox, submitGeminiFile, type GeminiFileStatus } from '../lib/aiBridge'

const QrScanner = lazy(() => import('./QrScanner').then((m) => ({ default: m.QrScanner })))
const SyncPanel = lazy(() => import('./SyncPanel').then((m) => ({ default: m.SyncPanel })))

function toCsv(matches: MatchEntry[], fieldIds: string[]): string {
  const header = ['matchNumber', 'teamNumber', 'scoutName', 'createdAt', ...fieldIds]
  const rows = matches.map((m) => [
    m.matchNumber,
    m.teamNumber,
    m.scoutName,
    Number.isFinite(m.createdAt) ? new Date(m.createdAt).toISOString() : '',
    ...fieldIds.map((id) => String(m.values[id] ?? '')),
  ])
  return [header, ...rows].map((r) => r.map((v) => `"${String(v).replace(/"/g, '""')}"`).join(',')).join('\n')
}

function download(filename: string, content: string, mime: string) {
  const blob = new Blob([content], { type: mime })
  const url = URL.createObjectURL(blob)
  const a = document.createElement('a')
  a.href = url
  a.download = filename
  a.click()
  URL.revokeObjectURL(url)
}

export function MatchList({ openCapture }: { openCapture: () => void }) {
  const { config, matches, removeMatch, addMatch, clearData } = useScoutStore()
  const fileRef = useRef<HTMLInputElement>(null)
  const [copied, setCopied] = useState(false)
  const [qrMatch, setQrMatch] = useState<MatchEntry | null>(null)
  const [scanning, setScanning] = useState(false)
  const [syncing, setSyncing] = useState(false)
  const [importMsg, setImportMsg] = useState<string | null>(null)
  const [importingAi, setImportingAi] = useState(false)
  const [confirmClear, setConfirmClear] = useState(false)
  const syncStatus = useSyncStore((s) => s.status)

  async function handleImport(files: File[]) {
    setImportingAi(true)
    try {
      let imported = 0
      let skipped = 0
      const errors: string[] = []
      const gemini = new Map<string, { status: GeminiFileStatus; filename: string }>()
      for (const file of files) {
        try {
          const parsed: unknown = await file.text().then(text => {
            try { return JSON.parse(text) as unknown } catch { return undefined }
          })
          if (!Array.isArray(parsed)) {
            if (file.size > 2_000_000) throw new Error('El resultado de Gemini supera 2 MB.')
            if (config.gameId !== 'ftc-biobuzz-2026') {
              throw new Error('Selecciona el juego FTC BIOBUZZ para importar resultados de Gemini.')
            }
            const status = await submitGeminiFile(file)
            gemini.set(status.id, { status, filename: file.name })
            continue
          }
          for (const raw of parsed) {
            const m = validateMatchEntry(raw)
            if (m.gameId !== config.gameId) {
              skipped++
              continue
            }
            await addMatch(m)
            imported++
          }
        } catch (e) {
          errors.push(`${file.name}: ${e instanceof Error ? e.message : 'archivo inválido'}`)
        }
      }
      const validated = new Set<string>()
      const notices: string[] = []
      for (const [id, { status, filename }] of gemini) {
        if (status.state === 'VALIDATED') validated.add(id)
        else if (status.state === 'PARTIAL') notices.push(`${filename}: faltan los equipos ${status.missing?.join(', ')}.`)
        else errors.push(`${filename}: ${status.error || 'El resultado no pasó la validación.'}`)
      }
      if (validated.size) {
        const captured = await importCaptureReports(validated)
        const saved = await saveAiEntries(captured)
        imported += saved.addedMatches
        if (!captured.matches.length) notices.push('El resultado se validó, pero no trae un número de partido utilizable.')
        else if (!saved.addedMatches) notices.push('Los registros de Gemini ya están en Scouting.')
      }
      setImportMsg([
        imported ? `✓ ${imported} registros de partido importados.` : '',
        skipped ? `${skipped} omitidos (otro juego).` : '',
        ...notices, ...errors,
      ].filter(Boolean).join('\n') || 'No había registros para importar.')
    } catch (e) {
      setImportMsg(`✗ Import falló: ${e instanceof Error ? e.message : 'archivo inválido'}`)
    } finally {
      setImportingAi(false)
      // sin esto, elegir el mismo archivo otra vez no dispara onChange
      if (fileRef.current) fileRef.current.value = ''
    }
  }

  async function handleCopy() {
    await navigator.clipboard.writeText(JSON.stringify(matches, null, 2))
    setCopied(true)
    setTimeout(() => setCopied(false), 1500)
  }

  async function saveAiEntries({ matches: entries, pits }: Awaited<ReturnType<typeof importAiMatches>>) {
      const existing = new Map(useScoutStore.getState().matches.map((match) => [match.id, match]))
      let addedMatches = 0
      for (const entry of entries.filter((row) => row.gameId === config.gameId)) {
        const current = existing.get(entry.id)
        if (!current) {
          await addMatch(entry)
          existing.set(entry.id, entry)
          addedMatches++
          continue
        }
        if (!entry.id.startsWith('capture-ai-')) continue
        const missing = Object.fromEntries(Object.entries(entry.values).filter(([key]) => current.values[key] === undefined))
        if (typeof current.values.notes === 'string' && typeof entry.values.notes === 'string') {
          const prefix = 'Datos pendientes de este robot · '
          const pending = entry.values.notes.split('\n').find(line => line.startsWith(prefix))
          const notes = current.values.notes.split('\n').filter(line => !line.startsWith(prefix))
          if (pending) notes.push(pending)
          const updated = notes.join('\n')
          if (updated !== current.values.notes) missing.notes = updated
        }
        if (Object.keys(missing).length) {
          await addMatch({ ...current, alliance: current.alliance ?? entry.alliance, values: { ...current.values, ...missing } })
          addedMatches++
        }
      }
      const pitStore = usePitStore.getState()
      const gamePits = pits.filter((pit) => pit.gameId === config.gameId)
      let addedPits = 0
      if (gamePits.length) await pitStore.init()
      for (const pit of gamePits) {
        const current = usePitStore.getState().reports.find((report) => report.id === pit.id)
        const missing = Object.fromEntries(Object.entries(pit.values).filter(([key]) => current?.values[key] === undefined))
        if (!Object.keys(missing).length) continue
        await pitStore.saveReport({ ...pit, values: { ...missing, ...current?.values } })
        addedPits++
      }
      return { addedMatches, addedPits }
  }

  async function handleAiImport() {
    setImportingAi(true)
    try {
      const inbox = config.gameId === 'ftc-biobuzz-2026' ? await scanGeminiInbox() : null
      const result = await importAiMatches()
      const { addedMatches, addedPits } = await saveAiEntries(result)
      const imported = addedMatches || addedPits ? `✓ ${addedMatches} registros de partido y ${addedPits} pits importados para revisión.` :
        result.matches.length ? 'No hay registros nuevos para el juego seleccionado.' :
        'Todavía no hay partidos completos y validados para importar.'
      setImportMsg([
        imported,
        inbox?.pending ? 'Hay descargas recientes o en uso. Vuelve a pulsar Importar partidos en unos segundos.' : '',
        inbox?.reviewFiles ? `${inbox.reviewFiles} archivos en la carpeta Por revisar. Cada uno tiene un .error.txt con el motivo.` : '',
      ].filter(Boolean).join('\n'))
    } catch (e) {
      setImportMsg(`✗ Importación AI falló: ${e instanceof Error ? e.message : 'backend no disponible'}`)
    } finally { setImportingAi(false) }
  }

  async function handleClearData() {
    setConfirmClear(false)
    try {
      await clearData()
      usePitStore.setState({ reports: [], loaded: true })
      setImportMsg('✓ Partidos y datos de pit borrados. Listo para comenzar desde cero.')
    } catch {
      setImportMsg('No se pudieron borrar los partidos.')
    }
  }

  const displayFields = config.gameId === biobuzzConfig.gameId ? [...config.fields, ...biobuzzConfig.fields.filter(field => !config.fields.some(current => current.id === field.id))] : config.fields
  const fieldIds = displayFields.map((f) => f.id)
  const [delId, setDelId] = useState<string | null>(null)
  const eventTeams = useEventStore((s) => s.teams)
  const eventMatches = useEventStore((s) => s.matches)
  const hasPoints = config.fields.some((f) => f.points !== undefined)

  const allianceOf = (m: MatchEntry) => {
    if (m.alliance === 'red' || m.alliance === 'blue') return m.alliance
    const r = eventMatches.find((x) => String(x.matchNumber) === m.matchNumber)
    if (!r) return null
    return r.red.map(String).includes(m.teamNumber) ? 'red' : r.blue.map(String).includes(m.teamNumber) ? 'blue' : null
  }
  const ptsOf = (m: MatchEntry) =>
    config.fields.reduce((sum, f) => {
      const v = m.values[f.id]
      if (f.points === undefined) return sum
      return sum + (f.type === 'toggle' ? (v === true ? f.points : 0) : typeof v === 'number' ? v * f.points : 0)
    }, 0)

  const exportActions: [string, Icon, () => void][] = [
    ['Exportar JSON', DownloadSimpleIcon, () => download(`${config.gameId}-matches.json`, JSON.stringify(matches, null, 2), 'application/json')],
    ['Exportar CSV', FileCsvIcon, () => download(`${config.gameId}-matches.csv`, toCsv(matches, fieldIds), 'text/csv')],
    [copied ? '✓ Copiado' : 'Copiar', CopyIcon, handleCopy],
      ['Importar JSON', UploadSimpleIcon, () => { if (!importingAi) fileRef.current?.click() }],
    ['Borrar datos', TrashIcon, () => setConfirmClear(true)],
  ]

  const rows = matches
    .slice()
    .sort((a, b) => Number(b.matchNumber) - Number(a.matchNumber) || Number(a.teamNumber) - Number(b.teamNumber))

  return (
    <div className="mx-auto flex max-w-[980px] flex-col gap-5 p-4 text-left sm:p-6">
      <div className="flex flex-wrap items-baseline justify-between gap-3">
        <h1 className="text-[32px] font-extrabold [font-stretch:75%]">Partidos</h1>
        <span className="text-sm text-n75">{matches.length} registros en este dispositivo</span>
      </div>

      <ScoutingSchedule />

      <div className="flex flex-wrap gap-2">
        {config.mode === 'FTC' && (
          <button onClick={openCapture}
            className="flex min-h-14 flex-[1_1_180px] items-center justify-center rounded-[14px] bg-n27 px-4 font-bold">
            Captura y Gemini
          </button>
        )}
        <button
          className="flex min-h-14 flex-[1_1_220px] items-center justify-center gap-2 rounded-[14px] bg-grn px-4 font-extrabold text-on-grn disabled:opacity-50"
          onClick={handleAiImport}
          disabled={importingAi}
        >
          {importingAi ? 'Importando partidos…' : 'Importar partidos'}
        </button>
        <button
          className="flex min-h-14 flex-[1_1_160px] items-center justify-center gap-2 rounded-[14px] bg-acc px-4 font-extrabold text-on-acc"
          onClick={() => setScanning(true)}
        >
          <ScanIcon size={22} weight="bold" />
          Escanear QR
        </button>
        <button
          className="flex min-h-14 flex-[1_1_160px] items-center justify-center gap-2 rounded-[14px] bg-n27 px-4 font-bold"
          onClick={() => setSyncing((v) => !v)}
        >
          <ArrowsLeftRightIcon size={22} weight="duotone" />
          Sincronización en vivo
          {syncStatus === 'connected' && <span className="h-2.5 w-2.5 rounded-full bg-grn" />}
        </button>
      </div>

      <div className="flex flex-wrap gap-1.5">
        {exportActions.map(([label, I, onClick]) => (
          <button
            key={label}
            className="flex min-h-11 items-center gap-1.5 rounded-[10px] border border-n33 px-3.5 text-sm font-semibold hover:bg-n215"
            onClick={onClick}
          >
            <I size={18} />
            {label}
          </button>
        ))}
        <input
          ref={fileRef}
          type="file"
          accept=".json,.txt,.md,application/json"
          multiple
          className="hidden"
          onChange={(e) => { if (e.target.files?.length) void handleImport(Array.from(e.target.files)) }}
        />
      </div>

      {confirmClear && (
        <div className="flex flex-wrap items-center gap-3 rounded-xl border border-n33 p-3">
          <p>Se borrarán todos los partidos y datos de pit guardados en este dispositivo.</p>
          <button className="rounded-lg bg-n27 px-3 py-2" onClick={() => setConfirmClear(false)}>Cancelar</button>
          <button className="rounded-lg bg-acc px-3 py-2 text-on-acc" onClick={handleClearData}>Confirmar borrado total</button>
        </div>
      )}
      {importMsg && <p role="status" className="whitespace-pre-line text-sm font-bold text-n75">{importMsg}</p>}

      {syncing && (
        <Suspense fallback={null}>
          <SyncPanel />
        </Suspense>
      )}

      {rows.length > 0 ? (
        <div className="flex flex-col gap-2">
          {rows.map((m) => {
            const side = allianceOf(m)
            const official = m.capture ? undefined : eventMatches.find((item) => item.matchNumber === Number(m.matchNumber))
            const confirming = delId === m.id
            const meta = [
              m.scoutName || '—',
              side ? `Alianza ${side === 'red' ? 'roja' : 'azul'}` : 'Sin alianza',
              ...(hasPoints ? [`${ptsOf(m)} pts${m.capture ? ' observados (parciales)' : ''}`] : []),
              ...(official?.redScore != null && official.blueScore != null
                ? [`Oficial ${official.redScore}–${official.blueScore}`]
                : []),
            ].join(' · ')
            return (
              <div key={m.id} className="grid grid-cols-[auto_minmax(0,1fr)_auto] items-center gap-3.5 rounded-[14px] bg-n215 py-3 pl-3.5 pr-3">
                <div
                  className={`flex h-[54px] w-[54px] flex-col items-center justify-center rounded-xl ${side === 'red' ? 'bg-bad-t' : side === 'blue' ? 'bg-blu-t' : 'bg-n27'}`}
                >
                  <span className="text-[10px] font-bold opacity-80">PART.</span>
                  <span className="font-mono text-xl font-bold leading-none">{m.matchNumber}</span>
                </div>
                <div className="flex min-w-0 flex-col gap-0.5">
                  <div className="flex flex-wrap items-baseline gap-2">
                    <button className="font-mono text-lg font-bold" onClick={()=>openTeam(m.teamNumber)}>{m.teamNumber}</button>
                    <span className="truncate font-semibold">
                      {eventTeams.find((t) => String(t.teamNumber) === m.teamNumber)?.name ?? 'Equipo'}
                    </span>
                  </div>
                  <span className="text-[13px] text-n75">{meta}</span>
                  <details className="mt-1 text-sm">
                    <summary className="cursor-pointer font-semibold">Ver scouting</summary>
                    {(['prematch', 'auto', 'teleop', 'endgame', 'subjective'] as const).map((phase) => {
                      const labels = { prematch: 'Inicio', auto: 'Autónomo', teleop: 'TeleOp', endgame: 'Endgame', subjective: 'Subjetivo' }
                      const fields = displayFields.filter((field) => field.phase === phase)
                      if (!fields.length) return null
                      return (
                        <section key={phase} className="mt-3">
                          <h2 className="font-bold">{labels[phase]}</h2>
                          <dl className="grid gap-1">
                            {fields.map((field) => {
                              const value = m.values[field.id]
                              if (field.type === 'fieldMap' && typeof value === 'string') {
                                const xy = value.split(',').map(Number)
                                if (xy.length === 2 && xy.every((p) => Number.isFinite(p) && p >= 0 && p <= 100)) {
                                  const [x, y] = xy
                                  return (
                                    <div key={field.id}>
                                      <dt className="text-n75">{field.label}</dt>
                                      <dd>
                                        <div className="relative mt-1 max-w-64 overflow-hidden rounded-md">
                                          <img src={field.imageUrl} alt="Mapa del campo" className="block w-full" />
                                          <span aria-hidden="true" className="absolute h-3 w-3 -translate-x-1/2 -translate-y-1/2 rounded-full bg-acc"
                                            style={{ left: `${x}%`, top: `${y}%` }} />
                                        </div>
                                        <span>X {x}%, Y {y}%{m.id.startsWith('capture-ai-') ? ' · estimado por vídeo' : ''}</span>
                                      </dd>
                                    </div>
                                  )
                                }
                              }
                              return (
                                <div key={field.id} className="break-words">
                                  <dt className="inline text-n75">{field.label} · </dt>
                                  <dd className="inline whitespace-pre-wrap">{value === true ? 'Sí' : value === false ? 'No' : value ?? 'Sin verificar'}</dd>
                                </div>
                              )
                            })}
                          </dl>
                        </section>
                      )
                    })}
                    <CaptureEvidence match={m} />
                  </details>
                </div>
                <div className="flex gap-1.5">
                  <button aria-label="QR" className="flex h-12 w-12 items-center justify-center rounded-xl bg-n27" onClick={() => setQrMatch(m)}>
                    <QrCodeIcon size={22} weight="duotone" />
                  </button>
                  {/* Borrar pide un segundo toque: antes un toque accidental borraba el registro */}
                  <button
                    className={`flex h-12 min-w-12 items-center justify-center gap-1.5 rounded-xl px-2.5 text-sm font-bold ${confirming ? 'bg-bad text-white' : 'bg-n27'}`}
                    onClick={() => {
                      if (confirming) {
                        removeMatch(m.id)
                        setDelId(null)
                      } else setDelId(m.id)
                    }}
                    onBlur={() => confirming && setDelId(null)}
                  >
                    <TrashIcon size={20} weight="duotone" />
                    {confirming && '¿Borrar?'}
                  </button>
                </div>
              </div>
            )
          })}
        </div>
      ) : (
        <div className="flex flex-col items-start gap-3 rounded-[18px] border border-dashed border-n33 px-6 py-8">
          <ClipboardTextIcon size={40} weight="duotone" className="text-n75" />
          <p className="text-xl font-bold">Todavía no hay partidos</p>
          <p className="max-w-[46ch] text-n75">
            Captura uno en Scouting o escanea el QR de otro scout. Todo se guarda en este dispositivo, aunque no haya internet.
          </p>
        </div>
      )}

      {qrMatch && (
        <div className="fixed inset-0 z-50 flex flex-col items-center justify-center gap-[18px] bg-n165 p-6 text-center">
          <p className="text-[17px] text-n75">
            Partido <b className="font-mono text-fg">{qrMatch.matchNumber}</b> · Equipo{' '}
            <b className="font-mono text-fg">{qrMatch.teamNumber}</b>
          </p>
          <div className="rounded-[14px] bg-white p-3.5">
            <QrCode text={compressMatch(qrMatch)} />
          </div>
          <p className="max-w-[34ch] text-sm text-n75">Que la central lo escanee en Partidos → Escanear QR. No necesita internet.</p>
          <button className="min-h-14 w-full max-w-[340px] rounded-[14px] bg-n27 font-bold" onClick={() => setQrMatch(null)}>
            Cerrar
          </button>
        </div>
      )}

      {scanning && (
        <Suspense fallback={null}>
          <QrScanner onClose={() => setScanning(false)} />
        </Suspense>
      )}
    </div>
  )
}
