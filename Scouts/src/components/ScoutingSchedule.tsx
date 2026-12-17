import { openTeam } from '../lib/autonomous'
import { useEffect, useRef, useState } from 'react'
import { ArrowsOutIcon, CalendarDotsIcon } from '@phosphor-icons/react'
import schedule from '../data/horario-mxtlq.json'
import { inputCls } from './ui'
import { useEventStore } from '../store/useEventStore'

const matches = schedule.matches
const storageKey = `scouting.schedule.current.v1.${schedule.eventId}`
const scheduleTime = new Intl.DateTimeFormat('es-MX', {
  timeZone: 'America/Mexico_City',
  hour: '2-digit',
  minute: '2-digit',
  hourCycle: 'h23',
})
const scheduleDate = new Intl.DateTimeFormat('es-MX', {
  timeZone: 'America/Mexico_City',
  dateStyle: 'long',
})
const matchRoles = ['Dos atrás', 'Anterior', 'Partido actual', 'Siguiente', 'Dos adelante']

function loadManualMatch() {
  const saved = Number(localStorage.getItem(storageKey))
  return matches.some((match) => match.number === saved) ? saved : null
}

export function ScoutingSchedule() {
  const officialMatches = useEventStore((state) => state.matches)
  const section = useRef<HTMLElement>(null)
  const [manualMatch, setManualMatch] = useState(loadManualMatch)
  const [now, setNow] = useState(Date.now)
  const [fullscreen, setFullscreen] = useState(false)
  const [expanded, setExpanded] = useState(false)

  useEffect(() => {
    if (manualMatch !== null) return
    const update = () => setNow(Date.now())
    update()
    const timer = window.setInterval(update, 1000)
    return () => window.clearInterval(timer)
  }, [manualMatch])

  useEffect(() => {
    const update = () => setFullscreen(document.fullscreenElement === section.current)
    document.addEventListener('fullscreenchange', update)
    return () => document.removeEventListener('fullscreenchange', update)
  }, [])

  useEffect(() => {
    if (!expanded) return
    const close = (event: KeyboardEvent) => {
      if (event.key === 'Escape') setExpanded(false)
    }
    document.addEventListener('keydown', close)
    return () => document.removeEventListener('keydown', close)
  }, [expanded])

  function selectMatch(value: string) {
    if (value) {
      localStorage.setItem(storageKey, value)
      setManualMatch(Number(value))
    } else {
      localStorage.removeItem(storageKey)
      setNow(Date.now())
      setManualMatch(null)
    }
  }

  async function toggleFullscreen() {
    if (expanded) {
      setExpanded(false)
      return
    }
    if (fullscreen) {
      await document.exitFullscreen()
      return
    }
    try {
      if (!document.fullscreenEnabled || !section.current) setExpanded(true)
      else await section.current.requestFullscreen()
    } catch {
      setExpanded(true)
    }
  }

  const startedIndex = matches.findLastIndex((match) => match.time <= now)
  const currentIndex = manualMatch === null
    ? Math.max(0, startedIndex)
    : matches.findIndex((match) => match.number === manualMatch)
  const firstVisible = Math.max(0, currentIndex - 2)
  const visible = matches.slice(firstVisible, currentIndex + 3)
  const status = manualMatch !== null
    ? 'Partido fijado manualmente'
    : startedIndex < 0 ? 'El horario todavía no empieza' : 'Partido estimado según la hora'

  return (
    <section
      ref={section}
      aria-labelledby="scouting-schedule-title"
      className={`p-4 fullscreen:overflow-auto fullscreen:bg-n12 fullscreen:p-5 sm:p-5 ${
        expanded ? 'fixed inset-0 z-50 overflow-auto overscroll-contain bg-n12' : 'rounded-[18px] bg-n215'
      }`}
    >
      <div className="mx-auto flex w-full max-w-[1100px] flex-col gap-4">
        <div className="flex flex-wrap items-start justify-between gap-3">
          <div>
            <h2 id="scouting-schedule-title" className="flex items-center gap-2 text-xl font-extrabold">
              <CalendarDotsIcon size={23} weight="duotone" className="text-acc-t" />
              Horario de scouting · {schedule.eventId}
            </h2>
            <p className="mt-1 text-sm text-n75">{scheduleDate.format(matches[0].time)} · Hora del centro de México</p>
          </div>
          <button
            type="button"
            onClick={toggleFullscreen}
            className="flex min-h-11 items-center gap-2 rounded-xl bg-n27 px-3 text-sm font-bold"
          >
            <ArrowsOutIcon size={18} aria-hidden="true" />
            {fullscreen || expanded ? 'Salir de pantalla completa' : 'Pantalla completa'}
          </button>
        </div>

        <div className="flex flex-wrap items-end justify-between gap-3">
          <label className="flex w-full max-w-64 flex-col gap-1.5 text-xs font-bold text-n75">
            Elegir partido actual
            <select className={inputCls} value={manualMatch ?? ''} onChange={(event) => selectMatch(event.target.value)}>
              <option value="">Automático por horario</option>
              {matches.map((match) => (
                <option key={match.number} value={match.number}>Partido {match.number} · {scheduleTime.format(match.time)}</option>
              ))}
            </select>
          </label>
          <p role="status" className={`text-sm font-semibold ${manualMatch !== null ? 'text-warn' : 'text-n75'}`}>{status}</p>
        </div>

        <ol className="grid gap-2.5">
          {visible.map((match, index) => {
            const offset = firstVisible + index - currentIndex
            const role = offset === 0 && manualMatch === null && startedIndex < 0 ? 'Primer partido' : matchRoles[offset + 2]
            const official = officialMatches.find((item) => item.matchNumber === match.number)

            return (
              <li
                key={match.number}
                aria-current={offset === 0 ? 'true' : undefined}
                className={`grid items-center gap-3 rounded-xl border p-3 sm:grid-cols-[minmax(115px,0.65fr)_1fr_1fr] ${
                  offset === 0 ? 'border-acc bg-acc/10' : 'border-n33 bg-n19'
                }`}
              >
                <div>
                  <p className={`text-xs font-bold ${offset === 0 ? 'text-acc-t' : 'text-n75'}`}>{role}</p>
                  <p className={`font-extrabold ${offset === 0 ? 'text-2xl' : 'text-lg'}`}>Partido {match.number}</p>
                  <time className="font-mono text-sm text-n75" dateTime={new Date(match.time).toISOString()}>{scheduleTime.format(match.time)}</time>
                  {official?.redScore != null && official.blueScore != null && (
                    <p className="mt-1 text-xs font-bold text-grn">Oficial: {official.redScore} · {official.blueScore}</p>
                  )}
                </div>
                {(['red', 'blue'] as const).map((alliance) => (
                  <div key={alliance} className={`min-w-0 rounded-lg border-l-4 bg-n215 px-3 py-2 ${
                    alliance === 'red' ? 'border-red-500' : 'border-blue-500'
                  }`}>
                    <p className="mb-1 text-xs font-bold text-n75">
                      {alliance === 'red' ? 'Alianza roja' : 'Alianza azul'}
                      {official?.[`${alliance}Score`] != null && ` · ${official[`${alliance}Score`]} pts oficiales`}
                    </p>
                    <ul className="grid gap-1.5">
                      {match[alliance].map((assignment) => (
                        <li key={assignment.station} className="flex flex-wrap items-baseline gap-x-2 text-sm">
                          <button className="font-mono font-extrabold" onClick={e=>{e.stopPropagation();openTeam(assignment.teamNumber)}}>#{assignment.teamNumber}</button>
                          <span className="font-semibold">{assignment.scoutId}</span>
                        </li>
                      ))}
                    </ul>
                  </div>
                ))}
              </li>
            )
          })}
        </ol>
      </div>
    </section>
  )
}
