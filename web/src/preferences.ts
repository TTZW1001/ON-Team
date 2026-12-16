import { api } from './api'
import type { RememberedSelection } from './selection-memory'
export type Theme = 'light' | 'dark'
export interface Preferences { theme: Theme; selection: RememberedSelection; byMode: Partial<Record<NonNullable<RememberedSelection['mode']>, RememberedSelection>>; notice: string | null }
export function applyTheme(theme: Theme) { document.documentElement.dataset.theme = theme }
let queue: Promise<unknown> = Promise.resolve()
export function savePreferences(value: Partial<Pick<Preferences,'theme'|'selection'>>) {
  const task = queue.then(() => api<Preferences>('preferences',value))
  queue = task.catch(() => undefined)
  return task
}
