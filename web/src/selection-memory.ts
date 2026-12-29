import type { Catalog, Params } from './types'
const selectionKeys = ['musicId','scoreId','mode','goal','boost','challengeConsumption','budgetMs','arenaLeagueId','arenaRank','difficulty','compareSongs','songBandId','minLevel','maxLevel','scoreOverrides','resultLimit','arenaSkillPreference','arenaAutoCompare','arenaUnlimited','perfectRate','missCount'] as const
export type RememberedSelection = Partial<Pick<Params, typeof selectionKeys[number] | 'eventId'>>

export function chooseDifficulty(choices: {scoreId:number;name:string}[], name='EXPERT') {
  return choices.find(d=>d.name===name) ?? choices.find(d=>d.name==='EXPERT') ?? choices.find(d=>d.name==='HARD') ?? choices.at(-1)
}

export function rememberSelection(previous: RememberedSelection, params: Params): RememberedSelection {
  const next = { ...previous }
  for (const key of selectionKeys) {
    if (params[key] !== undefined) Object.assign(next, { [key]: params[key] })
  }
  return next
}

export function restoreSelection(catalog: Catalog, saved: RememberedSelection, base: Params) {
  const params: Params = { ...base, ...saved, eventId: base.eventId }
  const notices: string[] = []
  const validEvent = (e:Catalog['events'][number])=>params.mode==='challenge'?e.challengeSupported:params.mode==='trial'?e.trialSupported:e.supported
  const event = catalog.events.find(e=>e.id===saved.eventId && validEvent(e))
    ?? catalog.events.find(e=>e.id===base.eventId && validEvent(e))
    ?? catalog.events.find(e=>e.status==='current' && validEvent(e))
    ?? catalog.events.filter(validEvent).at(-1)
  if(event)params.eventId=event.id
  const songs = params.mode === 'challenge'
    ? catalog.songs.filter(s => event?.challengeSongs.some(c => c.musicId === s.id)) : catalog.songs
  if (!songs.some(s => s.id === params.musicId) && songs[0]) {
    params.musicId = songs[0].id
    if (saved.musicId !== undefined) notices.push('上次歌曲不适用于当前资料或活动，已选择可用歌曲，请确认选曲。')
  }
  const song = songs.find(s => s.id === params.musicId)
  const savedSong=catalog.songs.find(s=>s.id===saved.musicId)
  params.difficulty=saved.difficulty ?? savedSong?.difficulties.find(d=>d.scoreId===saved.scoreId)?.name ?? 'EXPERT'
  if (song && (saved.scoreId===undefined || !song.difficulties.some(d => d.scoreId === params.scoreId) || !!saved.difficulty&&song.difficulties.find(d=>d.scoreId===params.scoreId)?.name!==saved.difficulty) && song.difficulties.length) {
    const chosen = chooseDifficulty(song.difficulties,params.difficulty)!
    params.scoreId = chosen.scoreId
    if (saved.scoreId !== undefined && (chosen.name !== params.difficulty || (!saved.difficulty && !savedSong?.difficulties.some(d=>d.scoreId===saved.scoreId) && saved.musicId === song.id))) notices.push('上次难度已不可用，已选择当前可用难度，请确认。')
  }
  if (params.mode === 'arena') {
    params.goal='score';delete params.boost;delete params.challengeConsumption;delete params.challengeMusicId
  } else if (params.mode === 'challenge') {
    delete params.boost
    params.challengeMusicId = event?.challengeSongs.find(c => c.musicId === params.musicId)?.challengeMusicId
    const cp = saved.challengeConsumption ?? base.challengeConsumption
    params.challengeConsumption = catalog.challengeOptions.find(o => o.count === cp)?.count ?? catalog.challengeOptions[0]?.count
    if (cp !== undefined && params.challengeConsumption !== cp) notices.push('上次 CP 消耗档位不适用于当前规则，请确认新的挑战 PT 消耗。')
    if (params.goal === 'power') { params.goal = 'pt'; notices.push('挑战演出不支持综合力目标，已选择活动 PT 最高。') }
  } else {
    delete params.challengeConsumption; delete params.challengeMusicId
    const boost = saved.boost ?? base.boost
    params.boost = catalog.boosts.find(o => o.count === boost)?.count ?? catalog.boosts[0]?.count
    if (boost !== undefined && params.boost !== boost) notices.push('上次 Live Boost 档位不适用于当前规则，请确认新的消耗。')
  }
  return { params, notices }
}
