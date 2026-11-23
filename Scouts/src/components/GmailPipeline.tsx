import { useEffect, useState } from 'react'
import type { MatchEntry } from '../lib/db'
import { getGmailPipeline, retryGmailMatch } from '../lib/aiBridge'

type Snapshot = Awaited<ReturnType<typeof getGmailPipeline>>

function date(value: string) {
  return new Date(value).toLocaleString()
}

export function GmailPipeline({ matches }: { matches: MatchEntry[] }) {
  const [snapshot, setSnapshot] = useState<Snapshot>()
  const [unavailable, setUnavailable] = useState(false)
  const [retrying, setRetrying] = useState<string>()
  const [retryError, setRetryError] = useState<string>()

  useEffect(() => {
    let active = true
    let busy = false
    const refresh = async () => {
      if (busy || document.visibilityState === 'hidden') return
      busy = true
      try {
        const data = await getGmailPipeline()
        if (active) {
          setSnapshot(data)
          setUnavailable(false)
        }
      } catch {
        if (active) setUnavailable(true)
      } finally {
        busy = false
      }
    }
    void refresh()
    const timer = window.setInterval(refresh, 10000)
    document.addEventListener('visibilitychange', refresh)
    return () => {
      active = false
      window.clearInterval(timer)
      document.removeEventListener('visibilitychange', refresh)
    }
  }, [])

  async function retry(id: string) {
    setRetrying(id)
    setRetryError(undefined)
    try {
      await retryGmailMatch(id)
      setSnapshot(await getGmailPipeline())
    } catch {
      setRetryError('No se pudo volver a poner el envío en cola. Actualiza el estado e inténtalo de nuevo.')
    } finally {
      setRetrying(undefined)
    }
  }

  return (
    <section className="rounded-[14px] bg-n215 p-4" aria-labelledby="gmail-pipeline-title">
      <h2 id="gmail-pipeline-title" className="text-lg font-bold">AI Scouting — Gmail Pipeline</h2>
      <div className="mt-2 text-sm text-n75" aria-live="polite">
        {unavailable && <p>Backend de captura desconectado. Los estados guardados pueden estar desactualizados.</p>}
        {snapshot && !snapshot.enabled && <p>{snapshot.configured ? 'Credenciales de Gmail incompletas.' : 'Puente Gmail desactivado.'}</p>}
        {!snapshot && !unavailable && <p>Consultando estado de Gmail…</p>}
        {snapshot?.pollError && <p>{snapshot.pollError}</p>}
        {snapshot?.lastPollAt && <p>Última consulta de Gmail {date(snapshot.lastPollAt)}</p>}
        {snapshot?.enabled && !snapshot.matches.length && <p>Sin partidos en el puente Gmail.</p>}
        {retryError && <p role="alert">{retryError}</p>}
      </div>
      {snapshot?.matches.map(job => {
        const imported = matches.filter(match => match.pipeline?.reportId === job.id && match.pipeline.source === job.source)
        const count = imported.length
        const importedAt = Math.max(0, ...imported.map(match => match.pipeline?.importedAt ?? 0))
        const milestones = [
          ['Video grabado', job.recordedAt], ['MP4 verificado', job.videoVerifiedAt],
          ['Correo enviado', job.sentAt], ['Espera de IA iniciada', job.waitingAt],
          ['JSON recibido de Gmail', job.receivedAt], ['Análisis Gemini iniciado', job.fallbackStartedAt],
          ['JSON validado', job.validatedAt],
        ]
        return (
          <details className="mt-3 rounded-lg border border-n33 p-3 text-sm" key={job.id}>
            <summary className="cursor-pointer font-semibold">
              {job.matchNumber ? `Partido ${job.matchNumber}` : job.id}
              {' · '}
              {job.state === 'ready' && count === 4 ? 'Importado a la tabla' :
                job.state === 'ready' ? 'Resultado disponible en el backend' :
                job.state === 'waiting' ? 'Esperando IA' :
                job.state === 'incomplete' ? 'Datos pendientes de revisión' :
                job.state === 'queued' ? 'En cola' :
                job.state === 'preparing' || job.state === 'submitting' ? 'Preparando envío' : 'Error de envío'}
            </summary>
            <ol className="mt-2 space-y-1 text-n75">
              {milestones.flatMap(([label, at]) => at ? [<li key={label}>{label} · {date(at)}</li>] : [])}
              {count > 0 && <li>{count} de 4 registros en la tabla de este dispositivo{importedAt > 0 && ` · ${date(new Date(importedAt).toISOString())}`}</li>}
            </ol>
            {job.error && <p className="mt-2">{job.errorAt && `${date(job.errorAt)} · `}{job.error}</p>}
            {job.replyError && <p className="mt-2">{job.replyErrorAt && `${date(job.replyErrorAt)} · `}{job.replyError}</p>}
            {job.resultError && <p className="mt-2">{job.resultError}</p>}
            {job.fallbackError && <p className="mt-2">{job.fallbackCompletedAt && `${date(job.fallbackCompletedAt)} · `}{job.fallbackError}</p>}
            {job.state === 'queued' && Boolean(job.retryAt) && <p>Próximo intento después de {date(new Date(job.retryAt! * 1000).toISOString())}</p>}
            {job.canRetry && (
              <button type="button" className="mt-2 rounded-lg bg-n27 px-3 py-2 font-semibold"
                disabled={Boolean(retrying)} onClick={() => void retry(job.id)}>
                {retrying === job.id ? 'Poniendo en cola…' : 'Reintentar envío'}
              </button>
            )}
          </details>
        )
      })}
    </section>
  )
}
