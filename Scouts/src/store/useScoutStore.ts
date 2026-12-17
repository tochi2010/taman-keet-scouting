import { mergeDatabaseEntry } from '../lib/mergeScouting'
import { create } from 'zustand'
import type { GameConfig } from '../types/gameConfig'
import { exampleGameConfig } from '../data/exampleGameConfig'
import { withPresetPoints } from '../data/presets'
import { useEventStore } from './useEventStore'
import { useNexusStore } from './useNexusStore'
import {
  saveGameConfig,
  loadGameConfig,
  saveMatch,
  cacheDatabaseMatches,
  listMatches,
  deleteMatch,
  clearAllScoutingData,
  type MatchEntry,
} from '../lib/db'
import { importScoutingData } from '../lib/importScouting'

const ACTIVE_GAME_KEY = 'activeGameId'

let databaseMatches: MatchEntry[] = []
const hiddenKey = 'scouting.hidden-database-matches.v1'
function hiddenMatches(): Set<string> {
  try { return new Set(JSON.parse(localStorage.getItem(hiddenKey) ?? '[]')) } catch { return new Set() }
}
function mergedMatches(local: MatchEntry[], gameId: string): MatchEntry[] {
  const hidden = hiddenMatches()
  const merged = new Map(databaseMatches.filter(m => m.gameId === gameId && !hidden.has(m.id)).map(m => [m.id, m]))
  for (const m of local) merged.set(m.id, m)
  return [...merged.values()]
}

interface ScoutState {
  config: GameConfig
  matches: MatchEntry[]
  databaseCount: number
  databaseSyncError: string
  databaseSyncedAt: number | null
  loaded: boolean
  importing: boolean
  setDatabaseMatches: (entries: MatchEntry[]) => Promise<void>
  init: () => Promise<void>
  setConfig: (config: GameConfig) => Promise<void>
  addMatch: (entry: MatchEntry) => Promise<void>
  removeMatch: (id: string) => Promise<void>
  clearData: () => Promise<void>
  importData: () => Promise<{ imported: number; skipped: number }>
}

export const useScoutStore = create<ScoutState>((set, get) => ({
  config: exampleGameConfig,
  matches: [],
  loaded: false,
  databaseCount: 0,
  databaseSyncError: '',
  databaseSyncedAt: null,
  importing: false,

  setDatabaseMatches: async (entries) => {
    const hidden = hiddenMatches()
    databaseMatches = await cacheDatabaseMatches(entries.filter(m => !hidden.has(m.id)), mergeDatabaseEntry)
    set({ databaseCount: databaseMatches.length, databaseSyncError: '', databaseSyncedAt: Date.now() })
    const config = get().config
    const local = await listMatches(config.gameId)
    if (get().config.gameId !== config.gameId) return
    set({ matches: mergedMatches(local, config.gameId) })
  },

  init: async () => {
    // Recordar el último gameId aplicado; si no, al recargar volvía siempre al config por defecto
    const activeId = localStorage.getItem(ACTIVE_GAME_KEY) ?? exampleGameConfig.gameId
    const stored = (await loadGameConfig(activeId)) ?? (await loadGameConfig(exampleGameConfig.gameId))
    const config = stored ? withPresetPoints(stored) : exampleGameConfig
    if (!stored) await saveGameConfig(exampleGameConfig)
    const matches = await listMatches(config.gameId)
    set({ config, matches: mergedMatches(matches, config.gameId), loaded: true })

    // Los datos de ejemplo se importan únicamente mediante “Importar JSON”.
    // Así una limpieza no vuelve a poblar la base local al recargar.
  },

  setConfig: async (config) => {
    // FRC y FTC son ligas distintas: sin esto, equipos/cronograma del evento FRC
    // sincronizado aparecían en FTC (sugerencias, nombres, pit, autocompletado)
    if (config.mode !== get().config.mode) {
      useEventStore.setState({ teams: [], rankings: [], matches: [], lastSyncedAt: null, error: null, scheduleError: null })
      useNexusStore.setState({ eventKey: '', matches: [], pits: {}, announcements: [], dataAsOfTime: null, raw: null, lastSyncedAt: null, error: null })
    }
    await saveGameConfig(config)
    localStorage.setItem(ACTIVE_GAME_KEY, config.gameId)
    const matches = await listMatches(config.gameId)
    set({ config, matches: mergedMatches(matches, config.gameId) })
  },

  addMatch: async (entry) => {
    await saveMatch(entry)
    set({ matches: [...get().matches.filter((m) => m.id !== entry.id), entry] })
  },

  removeMatch: async (id) => {
    if (databaseMatches.some(m => m.id === id)) {
      const hidden = hiddenMatches(); hidden.add(id); localStorage.setItem(hiddenKey, JSON.stringify([...hidden]))
    }
    await deleteMatch(id)
    set({ matches: get().matches.filter((m) => m.id !== id) })
  },

  clearData: async () => {
    localStorage.setItem(hiddenKey, JSON.stringify(databaseMatches.map(m => m.id)))
    await clearAllScoutingData()
    set({ matches: [] })
  },

  importData: async () => {
    set({ importing: true })
    try {
      const result = await importScoutingData()
      const config = get().config
      const newMatches = await listMatches(config.gameId)
      set({ matches: mergedMatches(newMatches, config.gameId), importing: false })
      return result
    } catch (error) {
      set({ importing: false })
      throw error
    }
  },
}))
