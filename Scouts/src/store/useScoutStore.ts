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
  mergeAiMatches,
  listMatches,
  deleteMatch,
  clearAllScoutingData,
  type MatchEntry,
} from '../lib/db'
import { importScoutingData } from '../lib/importScouting'

const ACTIVE_GAME_KEY = 'activeGameId'

interface ScoutState {
  config: GameConfig
  matches: MatchEntry[]
  loaded: boolean
  importing: boolean
  init: () => Promise<void>
  setConfig: (config: GameConfig) => Promise<void>
  addMatch: (entry: MatchEntry) => Promise<void>
  syncAi: (entries: MatchEntry[]) => Promise<number>
  removeMatch: (id: string) => Promise<void>
  clearData: () => Promise<void>
  importData: () => Promise<{ imported: number; skipped: number }>
}

export const useScoutStore = create<ScoutState>((set, get) => ({
  config: exampleGameConfig,
  matches: [],
  loaded: false,
  importing: false,

  init: async () => {
    // Recordar el último gameId aplicado; si no, al recargar volvía siempre al config por defecto
    const activeId = localStorage.getItem(ACTIVE_GAME_KEY) ?? exampleGameConfig.gameId
    const stored = (await loadGameConfig(activeId)) ?? (await loadGameConfig(exampleGameConfig.gameId))
    const config = stored ? withPresetPoints(stored) : exampleGameConfig
    if (!stored) await saveGameConfig(exampleGameConfig)
    const matches = await listMatches(config.gameId)
    set({ config, matches, loaded: true })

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
    set({ config, matches })
  },

  addMatch: async (entry) => {
    await saveMatch(entry)
    set({ matches: [...get().matches.filter((m) => m.id !== entry.id), entry] })
  },

  syncAi: async (entries) => {
    const gameId = get().config.gameId
    const changed = await mergeAiMatches(entries.filter(entry => entry.gameId === gameId))
    // Refresh even with no writes: another browser tab may have imported the rows first.
    const matches = await listMatches(gameId)
    if (get().config.gameId === gameId) set({ matches })
    return changed
  },

  removeMatch: async (id) => {
    await deleteMatch(id)
    set({ matches: get().matches.filter((m) => m.id !== id) })
  },

  clearData: async () => {
    await clearAllScoutingData()
    set({ matches: [] })
  },

  importData: async () => {
    set({ importing: true })
    try {
      const result = await importScoutingData()
      const config = get().config
      const newMatches = await listMatches(config.gameId)
      set({ matches: newMatches, importing: false })
      return result
    } catch (error) {
      set({ importing: false })
      throw error
    }
  },
}))
