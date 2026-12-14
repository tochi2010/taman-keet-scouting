import { useCallback, useEffect, useRef, useState, type FormEvent } from 'react'
import {
  ArrowRightIcon, CheckCircleIcon, ClipboardTextIcon, DownloadSimpleIcon,
  FilmStripIcon, FolderOpenIcon, PlayIcon, UploadSimpleIcon,
} from '@phosphor-icons/react'
import { submitGeminiFile } from '../lib/aiBridge'

const API = import.meta.env.VITE_SCOUT_API ?? '/ai-api'
const LOCAL = '/api/gemini-web-local'
const headers = { 'X-Scouting-Action': 'gemini-manual-import' }
const button = 'inline-flex min-h-11 items-center justify-center gap-2 rounded-xl px-3 py-2 text-sm font-bold disabled:cursor-not-allowed disabled:opacity-45'
const primary = button + ' bg-acc text-on-acc'
const secondary = button + ' bg-n27 text-fg'

type Clip = {
  id: string
  number: number
  durationSeconds?: number | null
  matchNumber: string | number | null
  state: string
  sent: boolean
  promptReady: boolean
  received: number
  missing: number[]
  error: string | null
  published: boolean
  sourceUrl: string | null
  redTeams: number[] | null
  blueTeams: number[] | null
  redScore: number | null
  blueScore: number | null
}

type Workspace = {
  enabled: boolean
  capture: string
  active: boolean
  captureMessage?: string | null
  captureInfo?: { elapsed_seconds?: number | null; detector_second?: number | null; match_elapsed_seconds?: number | null; started_at?: string | null; url?: string | null; bytes?: number; output?: string | null; preview_ready?: boolean }
  captureLogs?: { time: string; message: string }[]
  inbox: string | null
  clips: Clip[]
}

async function request(path: string, options?: RequestInit) {
  const response = await fetch(API + path, { cache: 'no-store', ...options })
  if (!response.ok) {
    const payload = await response.json().catch(() => null)
    throw new Error(typeof payload?.detail === 'string' ? payload.detail : 'No se pudo completar esta acción en Captura AI.')
  }
  return response
}

function progressLabel(clip: Clip) {
  if (clip.published) return 'En Scouting'
  if (clip.state === 'VALIDATED') return 'Validado'
  if (clip.error || clip.state === 'INVALID' || clip.state === 'EXPIRED') return 'Revisar resultado'
  if (clip.state === 'RECEIVED') return 'Validando'
  if (clip.received) return `${clip.received} de 4 archivos`
  if (clip.sent || ['WAITING', 'AWAITING_USER', 'AGENT_WORKING'].includes(clip.state)) return 'En Gemini'
  if (clip.promptReady) return 'Listo para Gemini'
  return clip.state === 'UNQUEUED' ? 'Solo video' : 'Preparando'
}

function isPending(clip: Clip) {
  return clip.state === 'READY' && !clip.sent && clip.received === 0
}

function TwitchSetup() {
  const [status, setStatus] = useState('')
  const [saving, setSaving] = useState(false)
  const action = { 'X-Scouting-Action': 'twitch-credentials' }

  async function loadStatus() {
    try {
      const response = await request('/api/settings/twitch', { headers: action })
      const { configured } = await response.json()
      setStatus(configured ? 'Hay credenciales de Twitch guardadas.' : 'Twitch todavía no está configurado.')
    } catch {
      setStatus('No se pudo revisar la configuración local de Twitch.')
    }
  }

  async function save(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    const form = event.currentTarget
    const fields = new FormData(form)
    setSaving(true)
    setStatus('Verificando con Twitch…')
    try {
      await request('/api/settings/twitch', {
        method: 'POST',
        headers: { ...action, 'Content-Type': 'application/json' },
        body: JSON.stringify({ clientId: fields.get('clientId'), clientSecret: fields.get('clientSecret') }),
      })
      form.reset()
      setStatus('Twitch verificó las credenciales. Se guardaron en API_KEYS.txt.')
    } catch (error) {
      setStatus(error instanceof Error ? error.message : 'No se pudo configurar Twitch.')
    } finally {
      setSaving(false)
    }
  }

  return (
    <details className="mt-3 text-sm" onToggle={event => { if (event.currentTarget.open) void loadStatus() }}>
      <summary className="cursor-pointer font-semibold">Configurar Twitch</summary>
      <form className="mt-3 grid gap-3 sm:grid-cols-2" onSubmit={save}>
        <label className="grid gap-1">Client ID
          <input name="clientId" required maxLength={128} autoComplete="off" spellCheck={false}
            className="min-h-11 rounded-xl border border-n33 bg-n12 px-3" />
        </label>
        <label className="grid gap-1">Client Secret
          <input type="password" name="clientSecret" required maxLength={128} autoComplete="new-password"
            className="min-h-11 rounded-xl border border-n33 bg-n12 px-3" />
        </label>
        <div className="flex flex-wrap items-center gap-3 sm:col-span-2">
          <button className={secondary} disabled={saving}>Verificar y guardar</button>
          <p role="status" aria-live="polite" className="text-n75">{status}</p>
        </div>
      </form>
    </details>
  )
}

function clock(seconds?: number | null) {
  if (seconds == null || !Number.isFinite(seconds)) return '—'
  const total = Math.max(0, Math.floor(seconds))
  const h = Math.floor(total / 3600)
  const m = Math.floor(total / 60) % 60
  const s = total % 60
  return [h, m, s].map(value => String(value).padStart(2, '0')).join(':')
}

function LiveMonitor({ workspace, offline }: { workspace: Workspace | null; offline: boolean }) {
  const info = workspace?.captureInfo
  const clips = workspace?.clips ?? []
  const labels: Record<string, string> = { IDLE: 'Sin captura', LISTENING: 'Capturando señal / buscando partido', IN_MATCH: 'Grabando partido', RECORDING: 'Grabando video', RECONNECTING: 'Reconectando señal', STOPPED: 'Detenido' }
  const pending = clips.filter(isPending).length
  const analyzing = clips.filter(c => ['AGENT_WORKING', 'WAITING', 'AWAITING_USER', 'RECEIVED'].includes(c.state)).length
  const done = clips.filter(c => c.state === 'VALIDATED' || c.published).length
  const issues = clips.filter(c => c.error || ['INVALID', 'EXPIRED', 'DOWNLOAD_FAILED'].includes(c.state)).length
  const tile = (label: string, value: string | number, detail?: string) => (
    <div className="min-w-0 rounded-xl bg-n12 p-3">
      <p className="text-xs text-n75">{label}</p>
      <p className="mt-1 break-words font-mono text-lg font-bold tabular-nums">{value}</p>
      {detail && <p className="mt-1 text-xs text-n75">{detail}</p>}
    </div>
  )
  return (
    <section aria-label="Monitor en vivo" className="mt-4 rounded-xl border border-n33 p-3 sm:p-4">
      <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
        <h3 className="font-bold">Monitor en vivo</h3>
        <span className="text-sm font-semibold">{offline ? 'Sin conexión · datos anteriores' : workspace ? (labels[workspace.capture] ?? workspace.capture) : 'Conectando…'}</span>
      </div>
      {info?.url && <p className="mb-3 break-all text-xs text-n75">Fuente: {info.url}</p>}
      <div className="grid grid-cols-2 gap-2 lg:grid-cols-4">
        {tile('Tiempo de captura', clock(info?.elapsed_seconds), 'Tiempo real desde el inicio')}
        {tile('Detector local', clock(info?.detector_second), 'Último segmento inspeccionado')}
        {tile('Partido actual', clock(info?.match_elapsed_seconds), 'Desde la trompeta detectada')}
        {tile('Último archivo', info?.bytes ? (info.bytes / 1048576).toFixed(1) + ' MB' : '—', 'Tamaño guardado, no bytes del directo')}
        {tile('Videos guardados', clips.length)}
        {tile('Listos para Gemini', pending)}
        {tile('En procesamiento', analyzing)}
        {tile('Validados / incidencias', done + ' / ' + issues)}
      </div>
      {info?.output && <p className="mt-2 break-all text-xs text-n75">Último archivo: {info.output}</p>}
      <p className="mt-2 text-xs text-n75">El detector usa la posición real del último segmento; puede ir detrás del directo. Tras reconectar, la posición de la fuente puede reiniciarse.</p>
      <details className="mt-3 text-sm" open>
        <summary className="cursor-pointer font-semibold">Actividad de captura</summary>
        <div className="mt-2 max-h-44 space-y-1 overflow-y-auto rounded-lg bg-n12 p-2 font-mono text-xs">
          {workspace?.captureLogs?.length ? [...workspace.captureLogs].reverse().map((log, index) => (
            <p key={log.time + '-' + index} className="break-words"><span className="text-n75">{log.time.split('T').pop()} · </span>{log.message}</p>
          )) : <p className="text-n75">Aún no hay actividad de captura.</p>}
        </div>
      </details>
    </section>
  )
}

type BridgeStatus = { stageStartedAt?: number | null; updatedAt?: number | null; state: string; message: string; matchId: string | null; running: boolean; available: boolean; stopRequested: boolean }

function GeminiBridgePanel({ enabled, clips }: { enabled: boolean; clips: Clip[] }) {
  const [status, setStatus] = useState<BridgeStatus | null>(null)
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  const bridgeHeaders = { 'X-Scouting-Action': 'gemini-desktop' }
  const endpoint = '/api/gemini-desktop'
  useEffect(() => {
    if (!enabled) return
    let active = true
    const controller = new AbortController()
    async function poll() {
      try {
        const response = await request(endpoint + '/status', { headers: { 'X-Scouting-Action': 'gemini-desktop' }, signal: controller.signal })
        const data = await response.json() as BridgeStatus
        if (active) setStatus(data)
      } catch {
        if (active) setStatus(null)
      }
    }
    void poll()
    const timer = window.setInterval(poll, 1500)
    return () => { active = false; controller.abort(); window.clearInterval(timer) }
  }, [enabled])
  async function control(action: 'start' | 'stop') {
    setBusy(true)
    setError('')
    try {
      const response = await request(endpoint + '/' + action, { method: 'POST', headers: bridgeHeaders })
      setStatus(await response.json() as BridgeStatus)
    } catch (e) {
      setError(e instanceof Error ? e.message : 'No se pudo controlar el puente.')
    } finally { setBusy(false) }
  }
  const labels: Record<string, string> = { STOPPED: 'Detenido', STARTING: 'Iniciando', LOGIN: 'Conectar Google', IDLE: 'Esperando partidos', UPLOADING: 'Subiendo video', ANALYZING: 'Analizando', VALIDATING: 'Validando JSON', OFFLINE: 'Sin conexión local', ERROR: 'Requiere atención' }
  const activeClip = clips.find(clip => clip.id === status?.matchId)
  const stageSeconds = status?.stageStartedAt != null ? Date.now() / 1000 - status.stageStartedAt : null
  return (
    <section className="rounded-[18px] border border-n33 bg-n215 p-4 sm:p-5">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div><h2 className="text-lg font-bold">Gemini · análisis automático (beta)</h2>
          <p className="mt-1 text-sm text-n75">Controla el puente local sin abrir CMD. Gemini se abre en su propia ventana de Chrome.</p></div>
        <span className="rounded-full bg-n27 px-3 py-1 text-sm font-semibold">{status ? (labels[status.state] ?? status.state) : 'No disponible'}</span>
      </div>
      <p role="status" className="mt-3 text-sm">{status?.message ?? 'Inicia Captura AI con el paquete de prueba actualizado.'}</p>
      <div className="mt-3 grid grid-cols-2 gap-2 sm:grid-cols-3">
        <div className="rounded-xl bg-n12 p-3"><p className="text-xs text-n75">Tiempo en esta etapa</p><p className="font-mono text-lg font-bold">{clock(stageSeconds)}</p></div>
        <div className="rounded-xl bg-n12 p-3"><p className="text-xs text-n75">Video asignado</p><p className="break-all font-mono text-sm font-bold">{activeClip ? activeClip.number + '.mp4' : status?.matchId ?? '—'}</p><p className="text-xs text-n75">{clock(activeClip?.durationSeconds)} de video</p></div>
        <div className="rounded-xl bg-n12 p-3"><p className="text-xs text-n75">Último estado recibido</p><p className="font-mono text-sm">{status?.updatedAt ? new Date(status.updatedAt * 1000).toLocaleTimeString() : '—'}</p></div>
      </div>
      <div className="mt-3 flex flex-wrap gap-2 text-xs" aria-label="Etapas del análisis">
        {['UPLOADING', 'ANALYZING', 'VALIDATING'].map(step => <span key={step} className={'rounded-full px-3 py-1 ' + (status?.state === step ? 'bg-acc font-bold text-on-acc' : 'bg-n27 text-n75')}>{labels[step]}</span>)}
      </div>
      <p className="mt-2 text-xs text-n75">Gemini Web no comparte el segundo interno ni el porcentaje de análisis. Se muestra la etapa real y el tiempo transcurrido, no una estimación ficticia.</p>
      {status?.stopRequested && <p className="mt-2 text-sm">Se detendrá al finalizar el trabajo actual.</p>}
      {status && !status.available && <p className="mt-2 text-sm">Falta el ejecutable del puente junto al lanzador.</p>}
      {error && <p role="alert" className="mt-2 text-sm">{error}</p>}
      <div className="mt-3 flex flex-wrap gap-2">
        <button className={primary} disabled={!enabled || !status?.available || status.running || busy} onClick={() => void control('start')}>Conectar e iniciar Gemini</button>
        <button className={secondary} disabled={!status?.running || status.stopRequested || busy} onClick={() => void control('stop')}>Detener análisis</button>
      </div>
      <p className="mt-3 text-xs text-n75">Al iniciar, autorizas el envío de los MP4 pendientes a Gemini Web. Inicia sesión directamente en Google si se solicita. No se usa una API key. Revisa las condiciones de uso y los resultados antes de publicarlos en Partidos.</p>
    </section>
  )
}

export function CaptureWorkspace({ openMatches }: { openMatches: () => void }) {
  const [workspace, setWorkspace] = useState<Workspace | null>(null)
  const [connectionError, setConnectionError] = useState('')
  const [selectedId, setSelectedId] = useState('')
  const [notice, setNotice] = useState('')
  const [busy, setBusy] = useState(false)
  const [url, setUrl] = useState('')
  const [prompt, setPrompt] = useState<{ id: string; text: string } | null>(null)
  const [pastedResult, setPastedResult] = useState('')
  const clipInput = useRef<HTMLInputElement>(null)
  const resultInput = useRef<HTMLInputElement>(null)

  const refresh = useCallback(async (signal?: AbortSignal) => {
    try {
      const response = await request(LOCAL + '/workspace', { signal })
      const data = await response.json() as Workspace
      setWorkspace(data)
      setConnectionError('')
    } catch (error) {
      if (!signal?.aborted) {
        setConnectionError(error instanceof Error ? error.message : 'Captura AI no está disponible.')
      }
    }
  }, [])

  useEffect(() => {
    const controller = new AbortController()
    let running = false
    async function poll() {
      if (running) return
      running = true
      try { await refresh(controller.signal) } finally { running = false }
    }
    void poll()
    const timer = window.setInterval(poll, 1800)
    return () => {
      controller.abort()
      window.clearInterval(timer)
    }
  }, [refresh])

  const clips = workspace?.clips ?? []
  const next = clips.find(isPending)
  const selected = clips.find(clip => clip.id === selectedId) ?? next ?? clips[0]
  const captureLabel = workspace?.capture === 'IN_MATCH' ? 'Grabando partido'
    : workspace?.active ? 'Captura en curso' : 'Sin captura activa'

  useEffect(() => {
    if (selected?.id && selected.id !== selectedId) setSelectedId(selected.id)
  }, [selected?.id, selectedId])

  async function perform(action: () => Promise<string>) {
    setBusy(true)
    setNotice('Procesando…')
    try {
      setNotice(await action())
    } catch (error) {
      setNotice(error instanceof Error ? error.message : 'No se pudo completar la acción.')
    } finally {
      setBusy(false)
      void refresh()
    }
  }

  function startCapture(event: FormEvent) {
    event.preventDefault()
    void perform(async () => {
      const link = new URL(url.trim())
      if (!['https:', 'http:'].includes(link.protocol) || link.username || link.password
          || !['youtube.com', 'www.youtube.com', 'm.youtube.com', 'youtu.be', 'twitch.tv', 'www.twitch.tv'].includes(link.hostname)) {
        throw new Error('Pega un enlace de YouTube o Twitch.')
      }
      const query = new URLSearchParams({ url: link.href, name: 'Scouting', signal_mode: 'true' })
      await request('/api/streams/start?' + query, { method: 'POST', headers })
      return 'Captura iniciada. Los videos aparecerán al terminar cada partido.'
    })
  }

  function importVideo(file: File) {
    void perform(async () => {
      if (file.size > 2_000_000_000) throw new Error('El MP4 supera el límite de 2 GB.')
      const data = new FormData()
      data.append('file', file)
      const response = await request(LOCAL + '/enqueue-clip', { method: 'POST', headers, body: data })
      const result = await response.json()
      setSelectedId(result.id)
      return 'MP4 guardado. El prompt aparecerá cuando esté listo.'
    })
  }

  function copyPrompt(clip: Clip) {
    void perform(async () => {
      const response = await request(LOCAL + `/workspace/${clip.id}/prompt`)
      const text = await response.text()
      setSelectedId(clip.id)
      setPrompt({ id: clip.id, text })
      try {
        await navigator.clipboard.writeText(text)
        return `Prompt de ${clip.number}.mp4 copiado.`
      } catch {
        return 'Selecciona y copia el prompt que aparece abajo.'
      }
    })
  }

  function copyVideoPath(clip: Clip) {
    void perform(async () => {
      const response = await request(LOCAL + `/workspace/${clip.id}/attachment`, { method: 'POST', headers })
      const { path } = await response.json()
      try {
        await navigator.clipboard.writeText(path)
        return 'Ruta copiada. Pégala en el selector de archivos de Gemini.'
      } catch {
        return `Ruta del video: ${path}`
      }
    })
  }

  function importResults(files: File[], pasted = false) {
    void perform(async () => {
      const messages: string[] = []
      const latest = new Map<string, Awaited<ReturnType<typeof submitGeminiFile>>>()
      for (const file of files) {
        try {
          const result = await submitGeminiFile(file, true)
          latest.set(result.id, result)
        } catch (error) {
          messages.push(`${file.name}: ${error instanceof Error ? error.message : 'archivo inválido'}`)
        }
      }
      for (const result of latest.values()) {
        setSelectedId(result.id)
        if (result.state === 'VALIDATED') messages.push('Resultado completo enviado a Partidos.')
        else if (result.state === 'PARTIAL') messages.push(`Faltan los equipos ${result.missing?.join(', ')}.`)
        else messages.push(result.error || 'El resultado requiere revisión.')
      }
      if (pasted && latest.size && [...latest.values()].every(result => result.state !== 'INVALID')) {
        setPastedResult('')
      }
      return messages.join('\n')
    })
  }

  return (
    <div className="mx-auto flex max-w-[1160px] flex-col gap-5 px-4 py-5 text-left sm:px-7 sm:py-8">
      <header className="flex flex-wrap items-end justify-between gap-3">
        <div>
          <h1 className="text-[32px] font-extrabold leading-tight [font-stretch:75%]">Captura y Gemini</h1>
          <p className="mt-1 text-sm text-n75">Graba, analiza en Gemini y recibe el resultado en Partidos.</p>
        </div>
        <span className="flex min-h-10 items-center gap-2 rounded-full bg-n27 px-4 text-sm font-semibold">
          <span aria-hidden className={`h-2 w-2 rounded-full ${workspace?.active ? 'bg-grn' : 'bg-n75'}`} />
          {workspace ? captureLabel : 'Conectando con Captura AI'}
        </span>
      </header>

      {connectionError && <p role="alert" className="rounded-xl bg-n27 p-3 text-sm">Captura AI no responde. {connectionError}</p>}
      {workspace && !workspace.enabled && <p className="rounded-xl bg-n27 p-3 text-sm">Selecciona el modo GEMINI_WEB_LOCAL en Captura AI para usar este flujo.</p>}

      <section className="rounded-[18px] border border-n33 bg-n215 p-4 sm:p-5">
        <div className="mb-3 flex items-center gap-2">
          <FilmStripIcon size={22} aria-hidden />
          <h2 className="text-lg font-bold">1. Graba o añade un video</h2>
        </div>
        <form className="flex flex-wrap items-center gap-2" onSubmit={startCapture}>
          <input
            aria-label="Enlace de YouTube o Twitch" type="url" required value={url}
            onChange={event => setUrl(event.target.value)} placeholder="Enlace de YouTube o Twitch"
            className="min-h-11 min-w-[200px] flex-1 rounded-xl border border-n33 bg-n12 px-3 text-sm"
          />
          <button className={primary} disabled={!workspace?.enabled || workspace.active || busy}>
            <PlayIcon size={16} /> Grabar partidos
          </button>
          {workspace?.active && (
            <button className={secondary} type="button" disabled={busy} onClick={() => void perform(async () => {
              await request('/api/streams/stop', { method: 'POST', headers })
              return 'Captura detenida.'
            })}>Detener</button>
          )}
          <button className={secondary} type="button" disabled={!workspace?.enabled || busy} onClick={() => clipInput.current?.click()}>
            <UploadSimpleIcon size={16} /> Añadir MP4
          </button>
        </form>
        <LiveMonitor workspace={workspace} offline={!!connectionError} />
        <TwitchSetup />
        {workspace?.captureMessage && <p className="mt-3 break-words text-xs text-n75">{workspace.captureMessage}</p>}
        <input ref={clipInput} className="hidden" type="file" accept=".mp4,video/mp4" onChange={event => {
          const file = event.target.files?.[0]
          event.target.value = ''
          if (file) importVideo(file)
        }} />
      </section>

      <GeminiBridgePanel enabled={!!workspace?.enabled && !connectionError} clips={clips} />

      {notice && <p role="status" className="whitespace-pre-line break-words rounded-xl bg-n27 px-4 py-3 text-sm">{notice}</p>}

      <div className="grid gap-4 lg:grid-cols-[minmax(215px,0.62fr)_minmax(0,1.38fr)]">
        <section className="rounded-[18px] border border-n33 bg-n215 p-4">
          <div className="mb-3 flex items-center justify-between gap-2">
            <h2 className="font-bold">Videos guardados</h2>
            <span className="rounded-full bg-n27 px-2.5 py-1 text-xs">{clips.length}</span>
          </div>
          {clips.length ? (
            <ul className="flex max-h-[360px] flex-col gap-1 overflow-y-auto">
              {clips.map(clip => (
                <li key={clip.id}>
                  <button
                    aria-pressed={selected?.id === clip.id}
                    className={`flex w-full items-center justify-between gap-2 rounded-xl px-3 py-2.5 text-left ${selected?.id === clip.id ? 'bg-n27' : 'hover:bg-n27'}`}
                    onClick={() => setSelectedId(clip.id)}
                  >
                    <span><strong className="font-mono">{clip.number}.mp4</strong>
                      {clip.durationSeconds != null && <span className="block text-xs text-n75">{clock(clip.durationSeconds)}</span>}
                      {clip.matchNumber != null && <span className="block text-xs text-n75">Partido {clip.matchNumber}</span>}
                    </span>
                    <span className={`text-right text-xs ${clip.published ? 'text-grn' : 'text-n75'}`}>{progressLabel(clip)}</span>
                  </button>
                </li>
              ))}
            </ul>
          ) : <p className="rounded-xl border border-dashed border-n33 p-4 text-sm text-n75">Aquí aparecerá el primer partido guardado, como 1.mp4.</p>}
          {next && <button className={secondary + ' mt-3 w-full'} onClick={() => setSelectedId(next.id)}>
            Próximo pendiente <ArrowRightIcon size={16} />
          </button>}
        </section>

        <section className="min-w-0 rounded-[18px] border border-n33 bg-n215 p-4 sm:p-5">
          <h2 className="text-lg font-bold">2. Analiza en Gemini Web</h2>
          {selected ? (
            <>
              <div className="my-3 flex flex-wrap items-center justify-between gap-2">
                <strong className="font-mono text-xl">{selected.number}.mp4</strong>
                <span className="rounded-full bg-n27 px-3 py-1 text-xs">{progressLabel(selected)}</span>
              </div>
              <video key={selected.id} className="aspect-video w-full rounded-xl bg-black" controls preload="metadata"
                src={API + `/api/streams/reports/${selected.id}/video`} />
              <div className="mt-3 flex flex-wrap gap-2">
                <button className={secondary} disabled={busy} onClick={() => copyVideoPath(selected)}><FolderOpenIcon size={17} /> Copiar ruta del MP4</button>
                <a className={secondary} href={API + `/api/streams/reports/${selected.id}/video`} download={`${selected.number}.mp4`}>
                  <DownloadSimpleIcon size={17} /> Descargar
                </a>
                <button className={primary} disabled={!selected.promptReady || busy} onClick={() => copyPrompt(selected)}>
                  <ClipboardTextIcon size={17} /> Copiar prompt
                </button>
                <a className={secondary} href="https://gemini.google.com/app" target="_blank" rel="noreferrer">Abrir Gemini</a>
                {selected.promptReady && !selected.published && selected.state === 'READY' && (
                  <button className={secondary} disabled={busy} onClick={() => void perform(async () => {
                    await request(LOCAL + `/workspace/${selected.id}/sent?sent=${!selected.sent}`, { method: 'POST', headers })
                    return selected.sent ? 'El video volvió a pendientes.' : 'Marcado como enviado a Gemini.'
                  })}>{selected.sent ? 'Volver a pendiente' : 'Marcar en Gemini'}</button>
                )}
              </div>
              {prompt?.id === selected.id && (
                <details className="mt-3 text-sm text-n75">
                  <summary className="cursor-pointer">Ver prompt copiado</summary>
                  <textarea aria-label="Prompt del partido" className="mt-2 w-full rounded-xl border border-n33 bg-n12 p-2 font-mono text-xs" rows={7} readOnly value={prompt.text} autoComplete="off" />
                </details>
              )}
              {selected.sourceUrl && <a className="mt-3 inline-block text-sm text-n75 underline" href={selected.sourceUrl}
                target="_blank" rel="noreferrer">Ver transmisión original</a>}
            </>
          ) : <p className="mt-3 text-sm text-n75">Cuando haya un video listo, podrás reproducirlo y copiar su prompt aquí.</p>}
        </section>
      </div>

      <section className="rounded-[18px] border border-n33 bg-n215 p-4 sm:p-5">
        <div className="flex flex-wrap items-start justify-between gap-3">
          <div>
            <h2 className="text-lg font-bold">3. Recibe los resultados</h2>
            <p className="mt-1 text-sm text-n75">
              {workspace?.inbox ? <>Guarda los cuatro JSON de Gemini en <code>{workspace.inbox}</code>. Scouting los importa automáticamente.</>
                : 'Importa los cuatro JSON descargados de Gemini.'}
            </p>
          </div>
          <button className={secondary} onClick={openMatches}>Ver Partidos <ArrowRightIcon size={16} /></button>
        </div>
        {selected && (
          <div className="mt-4 rounded-xl bg-n12 p-3">
            <div className="flex items-center justify-between gap-2 text-sm">
              <strong className="flex items-center gap-2">{selected.published && <CheckCircleIcon className="text-grn" size={20} />}{selected.number}.mp4 · {progressLabel(selected)}</strong>
              <span>{selected.received}/4 archivos</span>
            </div>
            <progress aria-label="Archivos de equipo recibidos" value={selected.received} max={4}
              className="mt-2 h-2 w-full accent-[var(--color-acc)]" />
            {!!selected.missing.length && <p className="mt-2 text-sm text-n75">Faltan los equipos {selected.missing.join(', ')}.</p>}
            {selected.error && <p role="alert" className="mt-2 text-sm">Revisar: {selected.error}</p>}
            {selected.redTeams && selected.blueTeams && (
              <p className="mt-2 text-sm">Rojo ({selected.redTeams.join(', ')}) {selected.redScore ?? '—'} · Azul ({selected.blueTeams.join(', ')}) {selected.blueScore ?? '—'}</p>
            )}
          </div>
        )}
        <div className="mt-3 flex flex-wrap gap-2">
          <button className={secondary} disabled={!workspace?.enabled || busy} onClick={() => resultInput.current?.click()}>Importar archivos manualmente</button>
          {selected?.state === 'VALIDATED' && !selected.published && (
            <button className={primary} disabled={busy} onClick={() => void perform(async () => {
              await request(LOCAL + `/${selected.id}/publish`, { method: 'POST', headers })
              return 'Resultado enviado a Partidos.'
            })}>Enviar a Partidos</button>
          )}
        </div>
        <input ref={resultInput} type="file" accept=".json,.txt,.md" multiple className="hidden" onChange={event => {
          const files = Array.from(event.target.files ?? [])
          event.target.value = ''
          if (files.length) importResults(files)
        }} />
        <details className="mt-3 text-sm">
          <summary className="cursor-pointer font-semibold">Pegar JSON de Gemini</summary>
          <form className="mt-2 flex flex-col items-start gap-2" onSubmit={event => {
            event.preventDefault()
            const text = pastedResult.trim()
            if (!text) return
            const blocks = [...text.matchAll(/```(?:json)?[ \t]*\r?\n([\s\S]*?)\r?\n```/gi)].map(match => match[1])
            const results = blocks.length ? blocks : [text]
            importResults(results.map((result, index) => new File([result], `Resultado ${index + 1}.json`)), true)
          }}>
            <textarea aria-label="JSON de Gemini" rows={5} value={pastedResult} onChange={event => setPastedResult(event.target.value)}
              placeholder="Pega el JSON de Gemini o sus bloques de código"
              className="w-full rounded-xl border border-n33 bg-n12 p-2 font-mono text-xs" />
            <button className={primary} disabled={busy || !workspace?.enabled || !pastedResult.trim()}>Validar y guardar</button>
          </form>
        </details>
      </section>
    </div>
  )
}
