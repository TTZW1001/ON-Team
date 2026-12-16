import { toRomaji } from 'wanakana'
import type { Song } from './types'

// Only transliterate supplied kana; no inferred kanji readings or invented translations.
export function normalize(value: string) {
  return toRomaji(value.normalize('NFKC')).normalize('NFKD').replace(/\p{M}/gu, '').toLowerCase().replace(/[\s\p{P}\p{S}]/gu, '')
}
export function matches(song: Song, query: string, band: number | '', difficulty: string) {
  if (band !== '' && !song.bandIds.includes(band)) return false
  if (difficulty && !song.difficulties.some(d => d.name === difficulty)) return false
  const terms = query.trim().split(/\s+/u).map(normalize).filter(Boolean)
  const fields = [song.name, ...song.titles, ...song.phonetics, String(song.id)].map(normalize)
  return terms.every(term => fields.some(field => field.includes(term)))
}
