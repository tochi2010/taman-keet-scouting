import type { MatchEntry } from './db'

/** Update machine observations while retaining deliberate local corrections. */
export function mergeDatabaseEntry(remote: MatchEntry, local?: MatchEntry): MatchEntry {
  if (!local) return remote
  const values = { ...remote.values }
  const previous = local.capture?.syncedValues
  for (const [key, value] of Object.entries(local.values)) {
    if (!previous || !Object.hasOwn(previous, key) || value !== previous[key]) values[key] = value
  }
  return { ...local, ...remote, values }
}
