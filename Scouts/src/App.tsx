import { lazy, Suspense, useEffect, useState } from 'react'
import { useRegisterSW } from 'virtual:pwa-register/react'
import {
  ChartBarIcon,
  ClipboardTextIcon,
  CalendarDotsIcon,
  GearSixIcon,
  HardDrivesIcon,
  ListChecksIcon,
  VideoCameraIcon,
  WifiSlashIcon,
  WrenchIcon,
  type Icon,
} from '@phosphor-icons/react'
import { useScoutStore } from './store/useScoutStore'
import { usePitStore } from './store/usePitStore'
import { useDisplayPrefsStore } from './store/useDisplayPrefsStore'
import { BRAND, useTeam, mayaGlyphs } from './data/team'
import { biobuzzConfig } from './data/biobuzzConfig'
import { MatchForm } from './components/MatchForm'
import { ConfigEditor } from './components/ConfigEditor'
import { MatchList } from './components/MatchList'
import { CaptureWorkspace } from './components/CaptureWorkspace'
import { EventsTab } from './components/EventsTab'
import { PitScouting } from './components/PitScouting'
import type { MatchEntry } from './lib/db'
import { AutomaticScouting } from './components/AutomaticScouting'
import { AutonomousScouting, TeamDetail } from './components/TeamDetail'
import { loadGameConfig } from './lib/db'

const Dashboard = lazy(() => import('./components/Dashboard/Dashboard').then((m) => ({ default: m.Dashboard })))

type Tab = 'autonomous' | 'automatic' | 'scout' | 'capture' | 'matches' | 'pit' | 'events' | 'dashboard' | 'admin'

const tabs: { id: Tab; label: string; icon: Icon }[] = [
  { id: 'autonomous', label: 'Autónomo', icon: ChartBarIcon },
  { id: 'scout', label: 'Scouting', icon: ClipboardTextIcon },
  { id: 'capture', label: 'Captura manual', icon: VideoCameraIcon },
  { id: 'automatic', label: 'Captura automática', icon: VideoCameraIcon },
  { id: 'matches', label: 'Partidos', icon: ListChecksIcon },
  { id: 'pit', label: 'Pit', icon: WrenchIcon },
  { id: 'events', label: 'Eventos', icon: CalendarDotsIcon },
  { id: 'dashboard', label: 'Análisis', icon: ChartBarIcon },
  { id: 'admin', label: 'Ajustes', icon: GearSixIcon },
]

export default function App() {
  const [detailTeam,setDetailTeam] = useState<string|null>(null)
  useEffect(()=>{function open(e:Event){setDetailTeam((e as CustomEvent<string>).detail)}window.addEventListener('scouting:team',open);return()=>window.removeEventListener('scouting:team',open)},[])
  const { init, loaded, config, matches, setConfig } = useScoutStore()
  const initPit = usePitStore((s) => s.init)
  const { theme, accFRC, accFTC } = useDisplayPrefsStore()
  const team = useTeam()
  const [tab, setTab] = useState<Tab>(() => {
    const view = new URLSearchParams(window.location.search).get('vista')
    if (view === 'autonomo') return 'autonomous'
    if (view === 'automatica') return 'automatic'
    if (view === 'captura') return 'capture'
    if (view === 'partidos') return 'matches'
    return 'scout'
  })
  const { needRefresh: [needRefresh], updateServiceWorker } = useRegisterSW()

  useEffect(() => {
    init()
  }, [init])

  useEffect(() => {
    if (loaded) initPit()
  }, [loaded, initPit])

  useEffect(() => {
    if (!loaded) return
    let stopped = false
    let busy = false
    async function syncDatabase() {
      if (busy) return
      busy = true
      try {
        const api = import.meta.env.VITE_SCOUT_API ?? '/ai-api'
        const response = await fetch(api + '/api/scouting/entries', { cache: 'no-store' })
        if (!response.ok) throw new Error(`Sincronización: HTTP ${response.status}`)
        const entries = await response.json() as MatchEntry[]
        if (!stopped) await useScoutStore.getState().setDatabaseMatches(entries)
      } catch { if (!stopped) useScoutStore.setState({ databaseSyncError: 'Sin conexión con Captura. Se muestran los registros guardados en este dispositivo.' }) }
      finally { busy = false }
    }
    void syncDatabase()
    const timer = window.setInterval(syncDatabase, 5000)
    return () => { stopped = true; window.clearInterval(timer) }
  }, [loaded])

  // Tema y acento viven en <html> para que los tokens lleguen también a modales y overlays
  useEffect(() => {
    document.documentElement.dataset.tk = theme
    document.documentElement.dataset.acc = config.mode === 'FTC' ? accFTC : accFRC
  }, [theme, accFRC, accFTC, config.mode])

  if (!loaded) {
    return <div className="p-8 text-center text-n72">Cargando…</div>
  }

  async function openCapturedMatches() {
    if (config.gameId !== biobuzzConfig.gameId) {
      await setConfig((await loadGameConfig(biobuzzConfig.gameId)) ?? biobuzzConfig)
    }
    setTab('matches')
  }

  const subtitle = `${config.gameName} · ${config.season}`
  const logo = (
    <div className="flex h-10 w-10 shrink-0 items-center justify-center rounded-xl bg-white text-[11px] font-extrabold text-brand [font-stretch:62%]">
      {team.number}
    </div>
  )

  const navButton = (t: (typeof tabs)[number], variant: 'bar' | 'rail' | 'wide') => {
    const active = tab === t.id
    const I = t.icon
    const icon = <I size={24} className="shrink-0" weight={active ? 'fill' : 'duotone'} />
    const tone = active ? 'text-fg' : 'text-n75'
    if (variant === 'wide')
      return (
        <button
          key={t.id}
          className={`flex min-h-14 w-full items-center gap-3 rounded-2xl px-4 font-semibold ${tone} ${active ? 'bg-n27' : ''}`}
          onClick={() => setTab(t.id)}
        >
          {icon}
          {t.label}
        </button>
      )
    return (
      <button
        key={t.id}
        className={`flex min-h-[60px] flex-1 flex-col items-center justify-center gap-1 text-[11px] font-bold ${tone}`}
        onClick={() => setTab(t.id)}
      >
        <span className={`flex h-[30px] w-[52px] items-center justify-center rounded-full ${active ? 'bg-n27' : ''}`}>{icon}</span>
        {t.label}
      </button>
    )
  }

  return (
    <div className="min-h-screen bg-n12 text-fg sm:flex">
      {/* iPad: riel angosto · compu (≥1080): riel ancho con marca */}
      <aside data-chrome className="sticky top-0 hidden h-screen shrink-0 flex-col bg-brand p-3 sm:flex sm:w-24 desk:w-60">
        {/* iPad: solo el logo arriba */}
        <div className="mb-6 flex justify-center desk:hidden">{logo}</div>
        <nav className="flex flex-col gap-1 desk:hidden">{tabs.map((t) => navButton(t, 'rail'))}</nav>
        <nav className="hidden flex-col gap-1 desk:flex">{tabs.map((t) => navButton(t, 'wide'))}</nav>
        <div className="mt-auto hidden desk:block">
          {/* Equipo que usa la app — personalizable en Ajustes */}
          <div className="mb-4 flex items-center gap-3 px-2">
            {logo}
            <div className="min-w-0">
              <p className="line-clamp-2 font-extrabold leading-tight">
                {team.name} {team.number}
              </p>
              <p className="truncate font-mono text-[11px] uppercase text-n75">{subtitle}</p>
            </div>
          </div>
          {/* Marca fija: siempre Tamán Keet 3933, lo use el equipo que lo use */}
          <div className="mb-3 flex items-end justify-between px-2" title={`${BRAND.name} ${BRAND.number}`}>
            <span className="tk-outline text-[84px] text-n75">{BRAND.number}</span>
            <span className="tk-maya flex flex-col gap-1 text-2xl">
              {mayaGlyphs(BRAND.number).map((g, i) => (
                <span key={i}>{g}</span>
              ))}
            </span>
          </div>
          <p className="flex items-center gap-2 rounded-xl bg-n27 p-3 text-xs">
            <HardDrivesIcon size={16} className="text-grn" />
            {matches.length} partidos en este dispositivo
          </p>
        </div>
      </aside>

      <div className="min-w-0 flex-1">
        {/* Teléfono: encabezado de marca con ajustes en el engrane */}
        <header data-chrome className="flex items-center gap-3 bg-brand px-4 py-3 sm:hidden">
          {logo}
          <div className="min-w-0 flex-1">
            <p className="truncate font-extrabold leading-tight">
              {team.name} {team.number}
            </p>
            <p className="truncate font-mono text-[11px] uppercase text-n75">{subtitle}</p>
          </div>
          <span className="flex items-center gap-1 rounded-full bg-n27 px-3 py-1 font-mono text-xs" title="Partidos guardados en este dispositivo">
            <WifiSlashIcon size={14} />
            {matches.length}
          </span>
          <button className="flex h-11 w-11 items-center justify-center rounded-xl" aria-label="Ajustes" onClick={() => setTab('admin')}>
            <GearSixIcon size={24} weight={tab === 'admin' ? 'fill' : 'duotone'} />
          </button>
        </header>

        {needRefresh && (
          <button className="w-full bg-acc py-2 text-sm font-bold text-on-acc" onClick={() => updateServiceWorker(true)}>
            Hay una versión nueva — toca para actualizar
          </button>
        )}

        <main className="mx-auto max-w-[1240px] pb-24 sm:pb-8">
          {tab === 'autonomous' && <AutonomousScouting />}
          {detailTeam && <TeamDetail key={detailTeam} team={detailTeam} onClose={()=>setDetailTeam(null)} />}
            <DatabaseSyncStatus openMatches={openCapturedMatches} />
          {tab === 'scout' && <MatchForm />}
          {tab === 'automatic' && <AutomaticScouting openMatches={openCapturedMatches} />}
          {tab === 'capture' && <CaptureWorkspace openMatches={openCapturedMatches} />}
          {tab === 'matches' && <MatchList openCapture={() => setTab('capture')} />}
          {tab === 'pit' && <PitScouting />}
          {tab === 'events' && <EventsTab />}
          {tab === 'dashboard' && (
            <Suspense fallback={<div className="p-8 text-center text-n60">Cargando análisis…</div>}>
              <Dashboard />
            </Suspense>
          )}
          {tab === 'admin' && <ConfigEditor />}
        </main>
      </div>

      <nav data-chrome className="fixed bottom-0 left-0 right-0 flex bg-brand pb-[env(safe-area-inset-bottom)] sm:hidden">
        {tabs.filter((t) => t.id !== 'admin').map((t) => navButton(t, 'bar'))}
      </nav>
    </div>
  )
}

function DatabaseSyncStatus({ openMatches }: { openMatches: () => void }) {
  const { databaseCount, databaseSyncError, databaseSyncedAt, config } = useScoutStore()
  if (!databaseCount && !databaseSyncError) return null
  return <aside className="mx-4 mt-4 flex flex-wrap items-center gap-3 rounded-xl border border-n33 bg-n215 p-3 text-sm" role="status">
    <span>{databaseSyncError || `${databaseCount} registros automáticos sincronizados · guardados en este dispositivo${databaseSyncedAt ? ' · '+new Date(databaseSyncedAt).toLocaleTimeString() : ''}`}</span>
    {databaseCount > 0 && config.gameId !== biobuzzConfig.gameId && <button className="rounded-lg bg-acc px-3 py-2 font-bold text-on-acc" onClick={openMatches}>Ver registros de BIOBUZZ</button>}
  </aside>
}
