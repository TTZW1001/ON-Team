<script setup lang="ts">
import { computed, nextTick, onMounted, onUnmounted, ref, watch } from 'vue'
import { api, authorize } from './api'
import SongPicker from './SongPicker.vue'
import SongExceptions from './SongExceptions.vue'
import Thumbnail from './Thumbnail.vue'
import LibraryManager from './LibraryManager.vue'
import ModalDialog from './ModalDialog.vue'
import ThemeToggle from './ThemeToggle.vue'
import { applyTheme, savePreferences, type Preferences, type Theme } from './preferences'
import { chooseDifficulty, rememberSelection, restoreSelection, type RememberedSelection } from './selection-memory'
import type { Catalog, ImageCache, Job, Params, State, Team } from './types'

const catalog = ref<Catalog>()
const state = ref<State>()
const error = ref('')
const theme = ref<Theme>('light')
const preferenceNotice = ref('')
const selectionNotice = ref('')
const preferenceError = ref('')
let remembered: RememberedSelection = {}
let byMode: Preferences['byMode'] = {}
let initialSelection = true
let rememberReady = false
const importing = ref(false)
let firstLogin=false
async function closeLibrary(){
  importing.value=false
  if(!firstLogin)return
  firstLogin=false
  try{
    if((await api<{cancelled:boolean}>('desktop/cancel-login',{})).cancelled)location.replace('/')
  }catch(e){error.value=String(e)}
}
const libraryTab=ref<'account'|'file'|'edit'>('account')
const infoOpen=ref(false)
function openLibrary(){libraryTab.value='account';importing.value=true}
const selecting = ref(false)
const imageCache = ref<ImageCache>()
const clearingImages = ref(false)
const imageMessage = ref('')
const submitting = ref(false)
const cancelling = ref(false)
const defaults: Params = { goal: 'pt', musicId: 100001, scoreId: 10000100, eventId: 3, budgetMs: 10000, boost: 0, mode: 'free',difficulty:'EXPERT',resultLimit:3 }
const params = ref<Params>({...defaults})
const eventFilter = ref('all')
const checking = ref(false)
const eventChosen = ref(false)
let revision = -1
let catalogCheckedAt = 0
const eventLabels: Record<string,string> = { current: '进行中', future: '已公布 · 未来', history: '历史', unknown: '未校时', uncertain: '临近边界 · 待核对' }
const filteredEvents = computed(() => catalog.value?.events.filter(e => eventFilter.value === 'all' || e.status === eventFilter.value) ?? [])
const seenJobs = new Set<string>()
interface Saved { id: string; team: Team; job: Job; label: string }
const history = ref<Saved[]>([])
const compareIds = ref<string[]>([])
let timer: ReturnType<typeof setTimeout> | undefined
let disposed = false
const active = computed(() => state.value?.job?.status === 'running')
const locked = computed(() => active.value || submitting.value || state.value?.busy)
const songsById = computed(() => new Map(catalog.value?.songs.map(s => [s.id, s])))
const song = computed(() => songsById.value.get(params.value.musicId))
const difficulty = computed(() => song.value?.difficulties.find(d => d.scoreId === params.value.scoreId))
const event = computed(() => catalog.value?.events.find(e => e.id === params.value.eventId))
const trial = computed(() => params.value.mode === 'trial')
const challenge = computed(() => params.value.mode === 'challenge')
const compareAll = computed(()=>params.value.compareSongs===true)
const arena = computed(() => params.value.mode === 'arena')
const perfectRateInput = ref<number | string>(100)
const perfectRateInvalid = computed(() => typeof perfectRateInput.value !== 'number' || !(perfectRateInput.value >= 0 && perfectRateInput.value <= 100))
const missCountInput = ref<number | string>(0)
const missCountInvalid = computed(() => typeof missCountInput.value !== 'number' || !Number.isSafeInteger(missCountInput.value) || missCountInput.value < 0)
const league = computed(() => catalog.value?.arena?.leagues.find(l=>l.id===params.value.arenaLeagueId))
const stageHelp = ref(false)
const availableSongs = computed(() => trial.value ? (catalog.value?.songs ?? []).filter(s=>event.value?.trialSongs?.some(r=>r.musicId===s.id)) : arena.value ? (catalog.value?.songs ?? []).filter(s=>league.value?.songIds.includes(s.id)).map(s=>({...s,difficulties:s.difficulties.filter(d=>league.value?.scoreIds.includes(d.scoreId))})) : challenge.value ? catalog.value?.songs.filter(s => event.value?.challengeSongs.some(c => c.musicId === s.id)) ?? [] : catalog.value?.songs ?? [])
const comparisonBands = computed(() => catalog.value?.bands.filter(b=>availableSongs.value.some(s=>s.bandIds.includes(b.id))) ?? [])
const freeComparison = computed(() => compareAll.value && params.value.mode==='free')
const comparisonSongs = computed(() => {
  const band=params.value.songBandId
  return !freeComparison.value || band==='all' ? availableSongs.value : availableSongs.value.filter(s=>s.bandIds.includes(band ?? -1))
})
const comparisonDifficulties = computed(() => [...new Set(comparisonSongs.value.flatMap(s=>s.difficulties.map(d=>d.name)))])
const levels = computed(() => [...new Set((catalog.value?.songs ?? []).flatMap(s=>s.difficulties.map(d=>d.level))
  .concat(params.value.minLevel || 0,params.value.maxLevel || 0))].filter(n=>n>0).sort((a,b)=>a-b))
const comparisonCharts = computed(() => {
  const {difficulty,minLevel,maxLevel,scoreOverrides}=params.value
  return comparisonSongs.value.flatMap(song=>{
    const chart=song.difficulties.find(d=>d.name===difficulty)
    if(!chart)return []
    const action=freeComparison.value ? scoreOverrides?.[chart.scoreId] : undefined
    const inRange=(!minLevel || chart.level>=minLevel) && (!maxLevel || chart.level<=maxLevel)
    const selected=!freeComparison.value || (action ? action==='include' : inRange)
    return [{song,chart,action,selected}]
  })
})
const batchCount = computed(() => comparisonCharts.value.filter(row=>row.selected).length)
function setException(id:number,action:string){
  const next={...params.value.scoreOverrides}
  if(action==='include'||action==='exclude')next[id]=action
  else delete next[id]
  params.value.scoreOverrides=next
}
function rangeLabel({minLevel:lo,maxLevel:hi}:Params){
  if(lo && hi)return lo===hi ? 'Lv.'+lo : 'Lv.'+lo+'–'+hi
  return lo?'Lv.'+lo+' 及以上':hi?'Lv.'+hi+' 及以下':''
}
function adjustRange(changed:'minLevel'|'maxLevel'){
  const p=params.value
  if(p.minLevel && p.maxLevel && p.minLevel>p.maxLevel){
    if(changed==='minLevel')p.maxLevel=p.minLevel
    else p.minLevel=p.maxLevel
  }
}
const extendedTime = computed(() => !arena.value || compareAll.value || params.value.arenaAutoCompare)
const budgetOptions = [{value:0,label:'不限时 · 可随时取消'},{value:3000,label:'3 秒 · 快速查看'},{value:10000,label:'10 秒'},
  {value:30000,label:'30 秒'},{value:60000,label:'1 分钟'},{value:180000,label:'3 分钟'},{value:300000,label:'5 分钟'},{value:600000,label:'10 分钟'}]
const modeIssue = computed(() => trial.value ? (!event.value?.trialSupported ? '请选择已支持的试炼活动' : '') : arena.value ? (!catalog.value?.arena?.supported ? catalog.value?.arena?.reason || '舞台资料尚未准备好，请检查游戏资料更新' : !league.value?.current ? league.value?.reason || '请选择舞台乐队' : !availableSongs.value.length ? '当前乐队还没有已开放的可计算歌曲' : '') : challenge.value ? (!event.value?.challengeSupported ? event.value?.challengeReason || '请选择支持挑战演出的活动' : !availableSongs.value.length ? '挑战歌曲资料缺失，暂不能计算' : !catalog.value?.challengeOptions.length ? '挑战 PT 消耗档位缺失，暂不能计算' : '') : !event.value?.supported ? '此活动的自由演出规则暂不支持' : !catalog.value?.boosts.length ? 'Live Boost 档位缺失，暂不能计算' : '')
const missionName = (n:number) => ({0:'沿用歌曲',1:'COMBO · 连击',2:'LUCK · 运气',3:'JUST · 精准判定'}[n] ?? '暂不支持')
const attributeName = (n:number) => n===99?'全属性':n===0?'沿用歌曲属性':`游戏指定属性（${n}）`
function stageTime(ms?:number){return ms==null?'尚未确认':new Intl.DateTimeFormat('zh-CN',{timeZone:'Asia/Shanghai',month:'2-digit',day:'2-digit',hour:'2-digit',minute:'2-digit',hour12:false}).format(ms)+' UTC+8'}
function stageLabel(p:Params){return `${catalog.value?.arena?.leagues.find(l=>l.id===p.arenaLeagueId)?.name ?? '舞台'} · ${p.arenaAutoCompare?'自动综合比较':`各段第 ${p.arenaRank} 名假设`}${p.arenaSkillPreference?` · ${missionName(p.arenaSkillPreference)} 成员优先`:''}`}
const canItems=computed(()=>!arena.value&&!trial.value&&(challenge.value?event.value?.challengeItems:event.value?.freeItems))
const canEarnPt=computed(()=>params.value.mode==='free'&&event.value?.earnChallengePt)
function alignMode() {
  if((params.value.goal==='items'&&!canItems.value)||(params.value.goal==='challengePt'&&!canEarnPt.value))params.value.goal='pt'
  if(!trial.value)delete params.value.trialMusicId
  if(trial.value){
    params.value.goal='score';params.value.missCount=0;missCountInput.value=0
    delete params.value.challengeMusicId;delete params.value.challengeConsumption
    delete params.value.arenaLeagueId;delete params.value.arenaRegulationId;delete params.value.arenaRank;delete params.value.arenaSkillPreference;delete params.value.arenaAutoCompare;delete params.value.arenaUnlimited
    if(!event.value?.trialSupported){const e=catalog.value?.events.find(e=>e.trialSupported&&e.status==='current') ?? catalog.value?.events.find(e=>e.trialSupported);if(e)params.value.eventId=e.id}
    if(!availableSongs.value.some(s=>s.id===params.value.musicId))params.value.musicId=availableSongs.value[0]?.id ?? 0
    if(!song.value?.difficulties.some(d=>d.scoreId===params.value.scoreId))params.value.scoreId=song.value?.difficulties.find(d=>d.name==='EXPERT')?.scoreId ?? song.value?.difficulties[0]?.scoreId ?? 0
    params.value.trialMusicId=event.value?.trialSongs?.find(r=>r.musicId===params.value.musicId)?.trialMusicId
    if(!catalog.value?.boosts.some(b=>b.count===params.value.boost))params.value.boost=0
    return
  }
  if (arena.value) {
    if(params.value.arenaAutoCompare===undefined)params.value.arenaAutoCompare=remembered.arenaAutoCompare ?? true
    if(params.value.arenaUnlimited===undefined&&params.value.arenaAutoCompare&&(remembered.arenaUnlimited ?? true))params.value.budgetMs=0
    if(!extendedTime.value&&(params.value.budgetMs===0||params.value.budgetMs>30000))params.value.budgetMs=30000
    params.value.arenaUnlimited=params.value.arenaAutoCompare&&params.value.budgetMs===0
    if(params.value.arenaSkillPreference===undefined)params.value.arenaSkillPreference=remembered.arenaSkillPreference ?? 0
    params.value.goal='score';delete params.value.boost;delete params.value.challengeMusicId;delete params.value.challengeConsumption
    const leagues=catalog.value?.arena?.leagues ?? []
    if(!leagues.some(l=>l.id===params.value.arenaLeagueId))params.value.arenaLeagueId=leagues.find(l=>l.id===remembered.arenaLeagueId)?.id ?? leagues[0]?.id
    params.value.arenaRegulationId=league.value?.current?.id
    const ranks=catalog.value?.arena?.rankOptions ?? []
    if(!ranks.includes(params.value.arenaRank ?? 0))params.value.arenaRank=ranks.includes(remembered.arenaRank ?? 0)?remembered.arenaRank:ranks.find(r=>r===3) ?? ranks[0]
    if(!availableSongs.value.some(s=>s.id===params.value.musicId)&&availableSongs.value[0])songChanged(availableSongs.value[0].id,'')
    if(!availableSongs.value.find(s=>s.id===params.value.musicId)?.difficulties.some(d=>d.scoreId===params.value.scoreId)){
      const chosen=chooseDifficulty(availableSongs.value.find(s=>s.id===params.value.musicId)?.difficulties ?? [],params.value.difficulty);if(chosen)params.value.scoreId=chosen.scoreId
    }
  } else if (challenge.value) {
    delete params.value.arenaLeagueId;delete params.value.arenaRegulationId;delete params.value.arenaRank;delete params.value.arenaSkillPreference;delete params.value.arenaAutoCompare;delete params.value.arenaUnlimited
    if (params.value.goal === 'power') params.value.goal = 'pt'
    delete params.value.boost
    if (!availableSongs.value.some(s => s.id === params.value.musicId) && availableSongs.value[0]) songChanged(availableSongs.value[0].id, '')
    params.value.challengeMusicId = event.value?.challengeSongs.find(c => c.musicId === params.value.musicId)?.challengeMusicId
    if (!catalog.value?.challengeOptions.some(o => o.count === params.value.challengeConsumption)) params.value.challengeConsumption = catalog.value?.challengeOptions.find(o => o.count === remembered.challengeConsumption)?.count ?? catalog.value?.challengeOptions[0]?.count
  } else {
    delete params.value.arenaLeagueId;delete params.value.arenaRegulationId;delete params.value.arenaRank;delete params.value.arenaSkillPreference;delete params.value.arenaAutoCompare;delete params.value.arenaUnlimited
    delete params.value.challengeMusicId; delete params.value.challengeConsumption
    if (!catalog.value?.boosts.some(o => o.count === params.value.boost)) params.value.boost = catalog.value?.boosts.find(o => o.count === remembered.boost)?.count ?? catalog.value?.boosts[0]?.count
    params.value.minLevel ??= 0
    params.value.maxLevel ??= 0
    if (params.value.songBandId!=='all' && !comparisonBands.value.some(b=>b.id===params.value.songBandId)) {
      params.value.songBandId = (comparisonBands.value.find(b=>song.value?.bandIds.includes(b.id)) ?? comparisonBands.value[0])?.id
    }
  }
  if(compareAll.value && params.value.goal==='power')params.value.goal='pt'
}
watch([() => params.value.mode, () => params.value.eventId, () => params.value.musicId,()=>params.value.arenaLeagueId], ()=>{if(rememberReady)alignMode()})
function arenaComparisonChanged(){
  if(params.value.arenaAutoCompare&&!compareAll.value)params.value.budgetMs=0
  params.value.arenaUnlimited=!!params.value.arenaAutoCompare&&params.value.budgetMs===0
}
watch(extendedTime, value=>{if(!value&&(params.value.budgetMs===0||params.value.budgetMs>30000))params.value.budgetMs=30000})
function comparisonChanged(){
  if(!compareAll.value)return
  alignMode()
  if(!challenge.value&&params.value.budgetMs>0&&params.value.budgetMs<60000)params.value.budgetMs=60000
}
watch(comparisonDifficulties, options=>{
  if(compareAll.value&&options.length&&!options.includes(params.value.difficulty ?? ''))params.value.difficulty=options.includes('EXPERT')?'EXPERT':options.at(-1)
})
watch(()=>params.value.budgetMs,value=>{if(rememberReady&&arena.value&&params.value.arenaAutoCompare)params.value.arenaUnlimited=value===0})
watch([()=>params.value.difficulty,compareAll],()=>{
  if(!rememberReady||compareAll.value)return
  const chosen=chooseDifficulty((arena.value?availableSongs.value.find(s=>s.id===params.value.musicId):song.value)?.difficulties ?? [],params.value.difficulty)
  if(chosen)params.value.scoreId=chosen.scoreId
})
function saveMode(){
  const mode=params.value.mode ?? 'free'
  remembered=rememberSelection({},params.value)
  if(mode!=='arena' && eventChosen.value && event.value?.status!=='current')remembered.eventId=params.value.eventId
  byMode[mode]=remembered
  return savePreferences({selection:remembered})
}
watch(params, async () => {
  if (!rememberReady) return
  try { await saveMode(); preferenceError.value='' }
  catch { preferenceError.value='选曲设置未能保存，关闭前请检查本机保存位置。卡库没有改变。' }
}, {deep:true})
async function toggleTheme() {
  theme.value = theme.value === 'light' ? 'dark' : 'light'; applyTheme(theme.value)
  try { await savePreferences({theme:theme.value}); preferenceError.value='' }
  catch { preferenceError.value='主题未能保存，下次启动可能恢复原设置。卡库没有改变。' }
}
const job = computed(() => state.value?.job)
const trialTotal = computed(()=>{
  const j=job.value,r=j?.result,rows=r?.songComparisons
  return j?.params.mode==='trial'&&rows?.length&&rows.length===r?.totalSongs&&rows.every(v=>v.bestTeam?.maxScore!=null) ? rows.reduce((sum,v)=>sum+(v.bestTeam?.maxScore ?? 0),0) : null
})
const rewardLabel=(goal?:Params['goal'])=>goal==='items'?'活动徽章':goal==='challengePt'?'挑战 PT':'活动 PT'
type Payout = Pick<Team,'estimatedPt'|'estimatedItems'|'estimatedReward'>
function payouts(team: Payout, goal?: Params['goal']) {
  const pt = {label:'活动 PT', value:team.estimatedPt}
  const items = {label:'活动徽章', value:team.estimatedItems ?? (goal==='items' ? team.estimatedReward : null)}
  const rows = goal==='items' ? [items,pt] : [pt,items]
  if (goal==='challengePt') rows.unshift({label:'挑战 PT',value:team.estimatedReward})
  return rows.filter(row=>row.value!=null)
}
function payoutText(team?: Payout, goal?: Params['goal']) {
  return team && payouts(team,goal).map(row=>number(row.value,2)+' '+row.label).join(' · ') || '—'
}
const targets = { items:'活动徽章最多', challengePt:'挑战 PT 获取最多', pt: '活动 PT 最高', score: '歌曲分数最高', power: '综合力最高' }
const phases: Record<string,string> = { loading: '正在读取卡库与谱面', quick: '快速候选已就绪', refine: '继续搜索并检查模型范围内的证明', evaluating: '正在复算候选队伍的分数与收益', comparison: '正在整理队伍对比',comparingSongs:'正在比较歌曲',arenaProof:'正在搜索并尝试证明稳健最优',arenaCandidates:'正在生成激奏候选队伍',comparingRanks:'正在交叉比较激奏名次组合', done: '计算已结束', cancelled: '已取消' }
const comparisons = computed(() => history.value.filter(h => compareIds.value.includes(h.id)))
const shownTeams = computed(() => job.value?.result?.teams ?? job.value?.partialTeams ?? job.value?.search?.teams ?? [])
const poolForMode = computed(() => state.value?.account.validation.cardPools?.[params.value.mode==='arena'?'arena':'live'])
const excludedCards = computed(() => {
  const pool = poolForMode.value
  return pool ? pool.members.excluded.length + pool.snaps.excluded.length : 0
})
const scopeLabel = (j: Job) => j.status==='completed' && j.result?.search.optimality==='proven' && j.result.search.completion==='Complete'
  ? (j.params.compareSongs?(j.params.mode==='trial'?'本次卡池各曲最优':'本次卡池榜首最优'):j.params.arenaAutoCompare?'本次卡池稳健最优':'本次卡池最优') : '当前候选 · 未证明最优'
function number(v: number | null | undefined, digits = 0) { return v == null ? '尚未完成' : v.toLocaleString('zh-CN', { maximumFractionDigits: digits }) }
function scoreText(t:Team){if(t.maxScore!=null)return number(t.maxScore);return t.meanScore!=null?number(t.meanScore,1):t.scoreInterval?number(Math.floor(t.scoreInterval.lower))+' ～ '+number(Math.ceil(t.scoreInterval.upper)):'尚未完成'}
function ratingText(team:Team) {
  const mean = team.meanRank==null ? '' : `平均评级 ${rankText(team.meanRank,team.meanRank)}`
  const maximum = team.maxRank==null ? '' : `最高分评级 ${rankText(team.maxRank,team.maxRank)}`
  const range = team.rankRange ? `范围 ${rankText(team.rankRange.minimum,team.rankRange.maximum)}` : ''
  return [mean,maximum,range].filter(Boolean).join(' · ')
}
function teamTitle(t:Team,index:number){return `队伍 ${index+1}${t.musicId?' · '+songLabel(t):''}${t.arenaSummary?.kind==='ceiling'?' · 最高估分上限':t.arenaSummary?.kind==='quick'?' · 快速候选':''}`}
function card(kind: 'members' | 'snaps', id: number | null) { return id == null ? undefined : catalog.value?.cards[kind][String(id)] }
function growth(kind: 'members' | 'snaps', id: number | null) { return state.value?.account.growth[kind].find(g => g.id === id) }
function cultivation(kind: 'members' | 'snaps', id: number | null) {
  if (id == null) return '未装备'
  const g = growth(kind, id)
  const skills = kind === 'snaps' ? state.value?.account.snapSkills[String(id)]?.normal.map(s => s.level).join(' / ') : g?.liveSkillLevel
  return `Lv.${g?.level ?? '未知'} · ${kind === 'members' ? '觉醒' : '突破'} ${g?.rank ?? '未知'}${kind === 'members' ? ` · 特训 ${g?.awake ?? '未知'}` : ''} · 普通技能 ${skills ?? '未知'}`
}
function gekisou(kind:'members'|'snaps',id:number|null){
  if(id==null)return ''
  const skills=card(kind,id)?.gekisouSkills ?? []
  return skills.map(s=>`${s.mission===0?'通用':s.mission==null?'类型未知':missionName(s.mission)} Lv.${kind==='members'?growth(kind,id)?.gekisouSkillLevel ?? '未知':state.value?.account.snapSkills[String(id)]?.gekisou.find(g=>g.id===s.id)?.level ?? '未知'}`).join(' / ') || '未记录激奏技能'
}
function songLabel(t:{musicId?:number;scoreId?:number}){
  const s=t.musicId==null ? undefined : songsById.value.get(t.musicId)
  const chart=s?.difficulties.find(d=>d.scoreId===t.scoreId)
  return [s?.name, chart && `${chart.name} Lv.${chart.level}`].filter(Boolean).join(' · ')
}
function difficultyChanged(){const name=difficulty.value?.name;if(name)params.value.difficulty=name}
function commitJudgements(){
  if(arena.value)return
  if(typeof perfectRateInput.value==='number'&&!perfectRateInvalid.value)params.value.perfectRate=perfectRateInput.value
  if(!trial.value&&typeof missCountInput.value==='number'&&!missCountInvalid.value)params.value.missCount=missCountInput.value
}
function switchMode(change:Event){
  const mode=(change.target as HTMLSelectElement).value as NonNullable<Params['mode']>
  if(!catalog.value||mode===params.value.mode)return
  commitJudgements()
  saveMode().catch(()=>{preferenceError.value='上个模式的设置未能保存。'})
  remembered=byMode[mode] ?? {}
  eventFilter.value='all'
  const restored=restoreSelection(catalog.value,remembered,{...defaults,mode,eventId:catalog.value.defaultEventId ?? params.value.eventId})
  params.value=restored.params
  selectionNotice.value=restored.notices.join(' ')
  eventChosen.value=remembered.eventId===params.value.eventId
  perfectRateInput.value=params.value.perfectRate ?? 100
  missCountInput.value=params.value.missCount ?? 0
  alignMode()
}
async function closeSelection(){
  if (!arena.value && (perfectRateInvalid.value || missCountInvalid.value)) {
    document.getElementById(perfectRateInvalid.value ? 'perfect-rate' : 'miss-count')?.focus()
    return
  }
  commitJudgements()
  try{await saveMode();preferenceError.value='';selectionNotice.value='';selecting.value=false}
  catch{preferenceError.value='设置未能保存，请检查本机保存位置后重试。'}
}
function songChanged(id: number, filter: string) {
  if(filter)params.value.difficulty=filter
  params.value.musicId = id
  const choices = (arena.value ? availableSongs.value.find(s=>s.id===id) : song.value)?.difficulties ?? []
  const chosen = chooseDifficulty(choices,filter || params.value.difficulty || remembered.difficulty || 'EXPERT')
  if (chosen) params.value.scoreId = chosen.scoreId
}
function label(p: Params) {
  const s = catalog.value?.songs.find(s => s.id === p.musicId)
  const d = s?.difficulties.find(d => d.scoreId === p.scoreId)
  const e = catalog.value?.events.find(e => e.id === p.eventId)
  const selection=p.compareSongs ? `比较歌曲 · ${p.difficulty}` : `${s?.name} ${d?.name}`
  if(p.mode==='arena')return `激奏舞台 · ${stageLabel(p)} · ${selection}`
  const exceptions=Object.keys(p.scoreOverrides ?? {}).length
  const band=p.mode==='free'&&p.compareSongs?(p.songBandId==='all'?'全部乐队':catalog.value?.bands.find(b=>b.id===p.songBandId)?.name):null
  return [p.mode==='trial'?'试炼乐曲':p.mode==='challenge'?'挑战演出':'自由演出',band,selection,band && rangeLabel(p),band && exceptions ? '例外 '+exceptions+' 首' : '',e?.name,p.mode==='challenge'?`消耗 ${p.challengeConsumption} 挑战 PT`:`Boost ${p.boost ?? 0}`,`Perfect ${p.perfectRate ?? 100}%`,p.missCount?`Miss ${p.missCount}`:'',targets[p.goal]].filter(Boolean).join(' · ')
}
function rankText(min: number, max: number) {
  const ranks = ['—','E','D','C','B','A','S','SS']
  return min === max ? ranks[min] : `${ranks[min]}～${ranks[max]}`
}
function accept(next: State) {
  if (next.welcomePreviewAvailable) { importing.value = true;libraryTab.value='file' }
  if (state.value && state.value.account.revision !== next.account.revision) { history.value = []; compareIds.value = []; seenJobs.clear() }
  state.value = next; authorize(next.token)
  const j = next.job
  if (j?.status === 'completed' && j.result && !seenJobs.has(j.id)) {
    seenJobs.add(j.id)
    const entries = j.result.teams.map((team, index) => ({ id: `${j.id}-${index}`, team, job: j, label: team.musicId ? songLabel(team) : label(j.params) }))
    history.value = [...entries, ...history.value].slice(0, 10)
    compareIds.value = entries.slice(0, 3).map(e => e.id)
  }
}
async function loadCatalog() {
  const next = await api<Catalog>('catalog')
  const changed = catalog.value && next.sources.datasetId !== catalog.value.sources.datasetId
  catalog.value = next
  catalogCheckedAt = performance.now()
  if (changed) { history.value = []; compareIds.value = []; seenJobs.clear() }
  const autoEvent = !eventChosen.value && next.defaultEventId != null ? next.defaultEventId : params.value.eventId
  const currentEvent = next.events.some(e => e.id === autoEvent) ? autoEvent : next.events.find(e => e.supported)?.id ?? autoEvent
  if (initialSelection) {
    const restored=restoreSelection(next,remembered,{...params.value,eventId:currentEvent})
    params.value=restored.params; selectionNotice.value=restored.notices.join(' ')
    perfectRateInput.value=params.value.perfectRate ?? 100
    missCountInput.value=params.value.missCount ?? 0
    eventChosen.value=remembered.eventId===params.value.eventId
    initialSelection=false
  } else if (changed || currentEvent !== params.value.eventId) {
    const restored=restoreSelection(next,rememberSelection(remembered,params.value),{...params.value,eventId:currentEvent})
    params.value=restored.params
    selectionNotice.value=restored.notices.join(' ')
  }
  alignMode()
}
async function refresh() {
  const next = await api<State>('state')
  if (!catalog.value || catalog.value.sources.datasetId !== next.datasetId || revision !== next.updates.revision || performance.now() - catalogCheckedAt > 30000) {
    await loadCatalog(); revision = next.updates.revision
  }
  accept(next)
}
async function checkUpdates() {
  checking.value = true
  try { await api('updates/check', {}); await refresh() } catch (e) { error.value = (e as Error).message }
  finally { checking.value = false }
}
async function loadImageStats() {
  try { imageCache.value = await api<ImageCache>('images/cache') } catch (e) { error.value = (e as Error).message }
}
async function clearImages() {
  clearingImages.value = true
  try {
    imageCache.value = await api<ImageCache>('images/clear', {}); await refresh()
    imageMessage.value = '图片缓存已清空；当前可见图片会按需重新缓存。'
  } catch (e) { error.value = (e as Error).message }
  finally { clearingImages.value = false }
}
async function poll() {
  try { await refresh() } catch { error.value = '与本机服务的连接中断，请检查启动终端。' }
  if (!disposed) timer = setTimeout(poll, 500)
}
onMounted(async () => {
  try {
    try {
      const saved=await api<Preferences>('preferences')
      theme.value=saved.theme;applyTheme(saved.theme);byMode=saved.byMode;remembered=saved.selection;preferenceNotice.value=saved.notice||''
    } catch { preferenceNotice.value='暂时无法读取上次设置，本次先使用默认设置。' }
    await refresh();await nextTick()
    const initial=sessionStorage.getItem('on-start');sessionStorage.removeItem('on-start')
    firstLogin=initial==='login'
    if(initial){libraryTab.value=initial==='manual'?'edit':'account';importing.value=true}
    rememberReady=true;timer = setTimeout(poll, 500)
  } catch (e) { error.value = String(e) }
})
onUnmounted(() => { disposed = true; clearTimeout(timer) })
async function start() {
  if (!arena.value && (perfectRateInvalid.value || missCountInvalid.value)) return
  submitting.value = true; cancelling.value = false; error.value = ''
  const request={...params.value}
  if(!freeComparison.value){
    delete request.songBandId
    delete request.minLevel
    delete request.maxLevel
    delete request.scoreOverrides
  }
  if (arena.value) { delete request.perfectRate; delete request.missCount }
  try { await api<Job>('jobs', request); await refresh() } catch (e) { error.value = (e as Error).message } finally { submitting.value = false }
}
async function cancel(keepResults = false) {
  cancelling.value = true
  try { await api('cancel', { id: job.value?.id, keepResults }); await refresh() } catch (e) { error.value = (e as Error).message } finally { cancelling.value = false }
}
function toggleComparison(id: string) { compareIds.value = compareIds.value.includes(id) ? compareIds.value.filter(i => i !== id) : [...compareIds.value.slice(-2), id] }
const fieldNames: Record<string,string> = { 'player.vipRank': 'TGW 等级', 'player.characterRanks': '角色评级', 'player.bandItemFacts': '乐器拥有状态或等级', 'player.characterTotalRank': '角色总评级' }
function issuePath(path: string) { return Object.entries(fieldNames).find(([key]) => path.startsWith(key))?.[1] ?? path.replace('eligible.members', '成员养成').replace('eligible.snaps', '留影养成').replace('liveSkillLevel', '普通技能等级').replace('level', '等级').replace('awake', '特训').replace('rank', '觉醒星数') }
</script>

<template>
  <main>
    <header class="app-header"><div><h1>ON-Team</h1><p>用自己的实际养成，比较一局演出的收益。</p></div><div class="header-actions"><button class="text-button" @click="infoOpen=true">更新游戏资料</button><ThemeToggle :theme="theme" :disabled="!state" @toggle="toggleTheme" /></div></header>
    <p v-if="preferenceNotice" class="small" role="status">{{ preferenceNotice }}</p>
    <p v-if="selectionNotice" class="small" role="status">{{ selectionNotice }}</p>
    <p v-if="preferenceError" class="warning" role="alert">{{ preferenceError }}</p>
    <p v-if="error" class="error" role="alert">{{ error }}</p>
    <p v-if="!catalog || !state" role="status">正在连接本机数据…</p>
    <template v-if="catalog && state">
      <p v-if="state.updates.phase==='checking'" class="small" role="status">正在后台检查游戏资料，可以先配队。</p>
      <p v-else-if="state.updates.phase==='waiting'" class="small" role="status">新资料已准备好，将在空闲时启用。</p>
      <section class="steps" aria-label="配队操作">
        <article>
          <div class="step-line"><span>01</span><h2>我的卡库</h2></div>
          <p>{{ state.account.counts.members }} 张成员 · {{ state.account.counts.snaps }} 张留影 · TGW {{ state.account.vipRank ?? '未知' }}</p>
          <p v-if="excludedCards && poolForMode" class="warning">当前模式可用 {{poolForMode.members.eligible}} 张成员卡、{{poolForMode.snaps.eligible}} 张留影。{{excludedCards}} 张卡暂不参加计算。</p>
          <p class="status-text">{{ state.account.counts.members<5||state.account.counts.snaps<5?'请至少添加 5 张成员和 5 张留影':state.account.validation.ready ? '卡库已准备好' : '请补充缺少的养成信息' }}</p>
          <button :disabled="locked" @click="openLibrary" aria-haspopup="dialog">管理卡库</button><p v-if="state.exportWatch.candidate" class="small" role="status">发现新的导出文件，打开更新入口查看差异。</p>
        </article>
        <article>
          <div class="step-line"><span>02</span><h2>歌曲与活动</h2></div>
          <p>{{compareAll?`比较 ${batchCount} 首 · ${params.difficulty}${freeComparison && rangeLabel(params) ? " · "+rangeLabel(params) : ""}`:`${song?.name} · ${difficulty?.name} Lv.${difficulty?.level}`}}</p>
          <p class="status-text">{{ modeIssue || (arena ? `激奏舞台 · ${stageLabel(params)}` : `${trial?'试炼乐曲':challenge?'挑战演出':'自由演出'} · ${event?.name} · ${targets[params.goal]}`) }}</p>
          <p v-if="!arena" class="small">预计 Perfect {{ params.perfectRate ?? 100 }}%<span v-if="params.missCount"> · Miss {{ params.missCount }}</span></p>
          <button :disabled="locked" @click="selecting = true" aria-haspopup="dialog">选择歌曲和活动</button>
        </article>
        <article>
          <div class="step-line"><span>03</span><h2>自动配队</h2></div>
          <p>按当前条件寻找合适队伍。</p><p class="status-text">{{ params.budgetMs===0 ? (!arena && params.missCount ? '不限时搜索，随后复核断连情景' : '不限时，搜索并尝试证明最优') : `计算时间 ${params.budgetMs / 1000} 秒` }} · 可随时取消</p>
          <button class="primary" :disabled="locked || state.account.counts.members<5 || state.account.counts.snaps<5 || !state.account.validation.ready || !!modeIssue || compareAll && !batchCount || !arena && (perfectRateInvalid || missCountInvalid)" @click="start">{{ submitting ? '正在启动…' : '开始自动配队' }}</button>
        </article>
      </section>

      <LibraryManager :open="importing" v-model:tab="libraryTab" :state="state" :locked="!!locked"
        :issue-path="issuePath" @close="closeLibrary" @changed="refresh" />

      <ModalDialog :open="selecting" title="歌曲与活动" @close="closeSelection">
      <section aria-label="选择计算条件">
        <p class="small">选好后点击“完成”，设置会自动记住。</p>
        <label>演出模式<select :value="params.mode" @change="switchMode" :disabled="locked"><option value="free">自由演出 · 单人</option><option value="challenge">挑战演出 · 活动指定歌曲</option><option value="trial">试炼乐曲 · 单次最高分</option><option value="arena">激奏舞台 · 参考配队</option></select></label>
        <section v-if="arena" class="panel" aria-label="激奏舞台设置">
          <p>先选你要打的乐队。配队只使用这个乐队的成员，留影可以跨乐队选择。</p>
          <p v-if="state.updates.phase==='retained'" class="warning">资料更新暂未完成，本次按已保存版本的舞台条件估分。请先核对游戏内的当前属性和三段任务；若不同，请暂不使用这份推荐。</p>
          <label>舞台乐队<select v-model="params.arenaLeagueId" :disabled="locked"><option v-for="l in catalog.arena?.leagues" :key="l.id" :value="l.id">{{ l.name }}</option></select></label>
          <p v-if="league?.current">第 {{ catalog.arena?.season?.id }} 赛季 · {{ attributeName(league.current.musicType) }}<br>三段任务：{{ league.current.missions.map(missionName).join(' / ') }}<br>本轮有效至 {{ stageTime(league.current.endAt) }}</p>
          <label class="check"><input type="checkbox" v-model="params.arenaAutoCompare" @change="arenaComparisonChanged" :disabled="locked">自动综合比较（推荐，不用猜名次）</label>
          <p v-if="params.arenaAutoCompare" class="small">先生成候选，再交叉比较三段名次组合。优先选择最低预计得分更高的队伍；不假设名次概率，也不保证实战每局最高分。不限时会继续搜索并尝试证明稳健最优；可随时取消。选择限时模式时，未完成会明确标记。</p>
          <label v-else>估分假设：每段排名<select v-model="params.arenaRank" :disabled="locked"><option v-for="n in catalog.arena?.rankOptions" :key="n" :value="n">每段第 {{ n }} 名</option></select></label>
          <label>成员技能偏好<select v-model="params.arenaSkillPreference" :disabled="locked"><option :value="0">自动比较（推荐）</option><option :value="1">优先 COMBO</option><option :value="3">优先 JUST</option><option :value="2">优先 LUCK</option></select></label>
          <p class="small">三段任务由本轮舞台规则决定，卡牌则拥有各自的激奏技能。自动比较已考虑任务与技能；指定偏好会在同角色有对应技能卡时仅比较这些卡，可能降低总分。留影仍自由比较。</p>
          <p v-if="!params.arenaAutoCompare" class="small">这里选择的是估分条件，不是预测你会拿到的名次。不同名次可能适合不同队伍；不确定时可以开启自动综合比较。</p>
          <button class="text-button" @click="stageHelp=!stageHelp">{{ stageHelp?'收起玩法说明':'激奏舞台怎么玩？' }}</button>
          <div v-if="stageHelp" aria-label="激奏舞台玩法说明">
            <p>可以把它理解为“按乐队参加的激奏对局”。先在游戏中选择乐队，使用同乐队的五位成员；根据当前的属性和三段任务挑选技能与留影。</p>
            <p>COMBO 看激奏段连击表现，JUST 看精准判定表现，LUCK 含随机因素。不能只看综合力或普通歌曲分数，激奏技能也会影响结果。</p>
            <p>这和挑战演出消耗挑战 PT 刷活动分不同。本助手先提供指定歌曲、给定名次的模型估分，不计算胜率或段位加分；抽到其他歌时结果可能变化，也不代表整个曲池都适用。</p>
            <p class="small">目前假设全 Perfect、能判定 Just 的音符全 Just，并平均比较 120 种技能顺序；实际表现和对手会影响结算。游戏内说明和实际结算为准。</p>
          </div>
        </section>
        <p v-if="modeIssue" class="warning" role="alert">{{ modeIssue }}。{{ arena ? '请检查资料更新，并确认游戏内当前的舞台条件。' : '请检查资料更新或选择其他已公布活动。' }}</p>
        <p v-if="trial && event?.trialUnavailable || challenge && event?.challengeUnavailable" class="warning">本活动有 {{trial ? event?.trialUnavailable : event?.challengeUnavailable}} 首歌曲暂不可计算。</p>
        <label class="check"><input type="checkbox" v-model="params.compareSongs" @change="comparisonChanged" :disabled="locked">{{trial?'逐曲搜索试炼队伍':challenge?'比较全部挑战歌曲，帮我选歌和队伍':'比较多首歌曲，帮我选歌和队伍'}}</label>
        <div v-if="freeComparison" class="form-grid">
          <label>歌曲乐队<select v-model="params.songBandId" :disabled="locked"><option value="all">全部乐队</option><option v-for="band in comparisonBands" :key="band.id" :value="band.id">{{band.name}}</option></select></label>
          <label>最低等级<select v-model="params.minLevel" :disabled="locked" @change="adjustRange('minLevel')"><option :value="0">不限</option><option v-for="lv in levels" :key="lv" :value="lv">Lv.{{lv}}</option></select></label>
          <label>最高等级<select v-model="params.maxLevel" :disabled="locked" @change="adjustRange('maxLevel')"><option :value="0">不限</option><option v-for="lv in levels" :key="lv" :value="lv">Lv.{{lv}}</option></select></label>
        </div>
        <SongExceptions v-if="freeComparison" :rows="comparisonCharts" :difficulty="params.difficulty" :disabled="!!locked" @change="setException" />
        <template v-if="!compareAll"><div class="song-cover"><Thumbnail :src="song?.thumbnail" :alt="`${song?.name ?? '歌曲'}封面`" :generation="state.imageGeneration" /><p>{{ song?.name }} · {{ song?.bandName }}</p></div>
        <SongPicker :songs="availableSongs" :bands="catalog.bands" :music-id="params.musicId" :disabled="!!locked || !!modeIssue" @choose="songChanged" /></template>
        <p v-if="freeComparison && !batchCount" class="warning">没有符合条件的谱面，请调整等级范围、难度、乐队或歌曲例外。</p>
        <p v-else-if="compareAll" class="small">所选难度有 {{batchCount}} 首可比较。歌曲越多耗时越长，限时内会优先给出当前候选。{{arena && params.arenaAutoCompare ? '先按同一名次筛歌，再对领先歌曲复核全部名次。' : !arena && !challenge && !trial ? '乐队只用于筛歌，配队使用本次可计算卡池。' : ''}}</p>
        <div class="form-grid">
          <label v-if="compareAll">比较难度<select v-model="params.difficulty" :disabled="locked"><option v-for="d in comparisonDifficulties" :key="d" :value="d">{{d}}</option></select></label>
          <label v-else>难度<select v-model="params.scoreId" :disabled="locked" @change="difficultyChanged"><option v-for="d in (arena ? availableSongs.find(s=>s.id===params.musicId)?.difficulties : song?.difficulties)" :key="d.scoreId" :value="d.scoreId">{{ d.name }} · Lv.{{ d.level }}</option></select></label>
          <label v-if="!arena">活动范围<select v-model="eventFilter" :disabled="locked"><option value="all">全部已公布活动</option><option value="current">进行中</option><option value="future">已公布的未来活动</option><option value="history">历史活动</option></select></label>
          <label v-if="!arena">活动<select v-model="params.eventId" :disabled="locked || !filteredEvents.length" @change="eventChosen = true"><option v-for="e in filteredEvents" :key="e.id" :value="e.id">{{ eventLabels[e.status] }} · {{ e.name }}（#{{ e.id }}）{{ (trial ? e.trialSupported : challenge ? e.challengeSupported : e.supported) ? '' : ' · 暂不支持' }}</option></select></label>
          <label v-if="challenge">挑战 PT 消耗<select v-model="params.challengeConsumption" :disabled="locked || !!modeIssue"><option v-for="b in catalog.challengeOptions" :key="b.count" :value="b.count">{{ b.count }} 挑战 PT · {{params.goal==='items'?'徽章':'活动 PT'}}倍率 ×{{ params.goal==='items'?b.rewardMultiplier:b.ptMultiplier }}</option></select></label>
          <label v-else-if="!arena">Boost 消耗<select v-model="params.boost" :disabled="locked"><option v-for="b in catalog.boosts" :key="b.count" :value="b.count">{{ b.count }} Boost{{trial?'（不影响最高分）':` · ${rewardLabel(params.goal)} 倍率 ×${params.goal==='items'?b.rewardMultiplier:b.ptMultiplier}`}}</option></select></label>
          <label>计算目标<select v-model="params.goal" :disabled="locked"><option v-if="!arena && !trial" value="pt">预计活动 PT 最高</option><option v-if="canItems" value="items">活动徽章最多</option><option v-if="canEarnPt" value="challengePt">挑战 PT 获取最多</option><option value="score">歌曲分数最高</option><option v-if="!challenge && !trial && !arena && !compareAll" value="power">综合力最高</option></select></label>
          <label v-if="!arena">预计 Perfect 率（%）<input id="perfect-rate" v-model.number="perfectRateInput" @change="commitJudgements" type="number" min="0" max="100" step="any" required :disabled="locked" :aria-invalid="perfectRateInvalid" aria-describedby="perfect-rate-help"></label>
          <label v-if="!arena && !trial">预计 Miss 数<input id="miss-count" v-model.number="missCountInput" @change="commitJudgements" type="number" min="0" step="1" required :disabled="locked" :aria-invalid="missCountInvalid" aria-describedby="perfect-rate-help"></label>
          <label>计算时间<select v-model="params.budgetMs" :disabled="locked"><option v-for="option in budgetOptions.filter(o=>extendedTime || o.value>0 && o.value<=30000)" :key="option.value" :value="option.value">{{option.label}}</option></select></label>
          <label>显示几项结果<select v-model="params.resultLimit" :disabled="locked"><option :value="3">最多 3 项</option><option :value="10">最多 10 项</option></select></label>
        </div>
        <p v-if="!arena" id="perfect-rate-help" :class="perfectRateInvalid || missCountInvalid ? 'warning' : 'small'">{{ perfectRateInvalid ? 'Perfect 率请输入 0 到 100 之间的数字。' : missCountInvalid ? 'Miss 数请输入 0 或更大的整数。' : trial ? '按填写的 Perfect 率模拟，其余为 Great；试炼最高分模式暂不模拟 Miss。' : '例如填 98.62% 和 1 Miss。Miss 计入非 Perfect，其余按 Great 模拟。' }}</p>
        <p v-if="!arena && !filteredEvents.length" class="small" role="status">当前资料中没有此范围的活动；已选活动保持不变。</p>
        <p v-if="!arena" class="small">已选活动：{{ event?.name }}（#{{ event?.id }}）· {{ eventLabels[event?.status ?? 'unknown'] }}。窗口：{{ event?.start }} ～ {{ event?.end }}。</p>
        <details v-if="!arena"><summary>计算说明</summary><p class="small">{{ state.clock.note }}。活动按已公布的时间识别。</p>
        <p class="small">{{ trial ? '试炼曲使用 Live Boost；按 120 种技能顺序中的单次最高分搜索，技能顺序随机，实际每局不保证达到。每首歌可以使用不同队伍，奖励看各曲最高分之和。暂不计算试炼目标任务的完成奖励。' : challenge ? '挑战 PT 是入场消耗，与获得的活动 PT 不同。本工具不读取剩余挑战 PT，请在游戏中确认余额。' : '自由演出使用 Live Boost。' }}<span v-if="!trial">消耗档位及倍率从同版游戏资料经原引擎读取。按填写的 Perfect 率模拟，120 种技能顺序等权平均。收益为单局模型预估。</span></p></details>
      </section>

      </ModalDialog>

      <section v-if="job" class="panel progress-panel" aria-live="polite" aria-label="计算进度">
        <div class="section-line"><h2>{{ job.status === 'cancelled' ? '任务已取消' : job.status === 'failed' ? '任务未完成' : phases[job.phase] || '正在计算' }}</h2><div v-if="active" class="progress-actions">
          <button v-if="job.params.compareSongs && job.songsReady" :disabled="cancelling" @click="cancel(true)">停止并保留结果</button>
          <button :disabled="cancelling" @click="cancel()">{{ cancelling ? '正在停止…' : '取消计算' }}</button>
        </div></div>
        <progress v-if="active" aria-label="后台计算进行中"></progress>
        <p>{{ label(job.params) }}</p>
        <p v-if="active && job.songProgress">{{job.songProgress.stage==='refine'?`第 ${job.songProgress.round} 轮复核`:'正在逐首估分'}} · {{job.songProgress.done}} / {{job.songProgress.total}} 首 · {{catalog.songs.find(song=>song.id===job?.songProgress?.musicId)?.name}}</p>
        <p v-if="job.arenaProgress">已交叉比较 {{job.arenaProgress.done}} / {{job.arenaProgress.total}} 种名次组合 · {{job.arenaProgress.candidates}} 支候选队伍</p>
        <p class="small">已用 {{ number((job.elapsedMs || 0) / 1000, 1) }} 秒<span v-if="job.cacheHit"> · 命中本地结果缓存</span><span v-if="job.search"> · 已访问 {{ number(job.search.visited) }} 个候选 · {{ scopeLabel(job) }}</span></p>
        <p v-if="job.params.mode==='arena'" class="small">LUCK 随机计算可能返回平均分数的上下界；区间重叠时先后仍可能未证明。结果只适用于所选歌曲和轮换，不预测对手名次、胜率或段位收益。</p>
        <p v-if="job.params.mode==='arena' && catalog.arena?.leagues.find(l=>l.id===job?.params.arenaLeagueId)?.current?.id!==job.params.arenaRegulationId" class="warning">这份结果的舞台规则已过期或尚未确认，请重新选择当前条件配队。</p>
        <p v-if="active && job.search?.teams.length">快速候选已可查看，正在继续搜索或复算比较指标；未完成的指标暂不填写。</p>
        <p v-if="job.status === 'completed' && !shownTeams.length" class="warning">预算内没有得到完整队伍，请增加预算或选择其他歌曲。</p>
        <p v-if="job.status === 'cancelled'" class="small">后台进程已停止，未完成输出不会作为正式结果缓存。</p>
        <p v-if="job.result?.search.exitReason==='stoppedWithResults'" class="small">已停止精搜，保留停止前算出的候选。重新开始可以继续尝试寻找更好的队伍。</p>
        <p v-if="job.error" class="error">{{ job.error }}</p><p v-for="notice in job.notices" :key="notice" class="warning">{{ notice }}</p>
      </section>

      <section v-if="shownTeams.length && job?.status !== 'cancelled' && job?.status !== 'failed'" aria-label="推荐队伍">
        <div class="section-line"><h2>推荐与对比</h2><span class="badge">{{ job ? scopeLabel(job) : '' }}</span></div>
        <p v-if="state.updates.phase==='retained' || state.account.pendingGrowth || catalog.sources.compatibility?.missingCharts || catalog.sources.compatibility?.omittedSongs" class="warning">本次配队使用本机资料与已匹配卡库。<span v-if="state.account.pendingGrowth"> {{state.account.pendingGrowth}} 项养成待匹配。</span><span v-if="catalog.sources.compatibility?.missingCharts"> {{catalog.sources.compatibility.missingCharts}} 张谱面待公开。</span><span v-if="catalog.sources.compatibility?.omittedSongs"> {{catalog.sources.compatibility.omittedSongs}} 首歌曲暂不可计算。</span></p>
        <p v-if="job?.cardPool" class="small">{{job.params.mode==='arena'?'舞台筛选前卡池':'本次计算卡池'}} · {{job.cardPool.members.eligible}} 张成员卡 · {{job.cardPool.snaps.eligible}} 张留影<span v-if="job.cardPool.members.excluded.length || job.cardPool.snaps.excluded.length"> · 暂不参算 {{job.cardPool.members.excluded.length + job.cardPool.snaps.excluded.length}} 张</span></p>
        <p v-if="job?.previousData" class="small">这份结果使用更新前的游戏资料。重新配队会使用新资料。</p>
        <p class="small">{{ job?.params.mode==='trial' ? '试炼按单次最高分排序；技能顺序随机，实际每局不保证达到该分数。三首曲目可分别配队，卡牌可以重复使用。' : job?.params.mode==='arena' ? '激奏结果是所选歌曲、轮换和名次条件下的模型估分。' : '单局收益为模型预估。最优范围仅限当前模型、已导入卡池及所选条件。' }}</p>
        <p v-if="job?.params.missCount" class="small">{{ job.params.goal==='power' ? '按综合力排序。' : '按三种断连情景中最低的均值排序。' }}评级只覆盖已复核的位置和技能顺序。{{ active ? '复核完成前，快速估分按居中断连计算。' : '' }}</p>
        <p v-if="trialTotal!=null" class="small">可计算曲目的候选最高分合计：{{number(trialTotal)}}。每首曲目独立累计最高分。</p>
        <p v-if="job?.result?.screenRank" class="small">{{job.result.rankCheckedCount ? `推荐区按全部名次复核结果排序（${job.result.rankCheckedCount} 首）。` : `目前按每段第 ${job.result.screenRank} 名的估分排序，尚未完成全部名次复核。`}}</p>
        <p v-if="job?.status==='completed' && shownTeams.length < (job.params.resultLimit ?? 3)" class="small">本次得到 {{shownTeams.length}} 项符合条件的结果。</p>
        <p v-if="job?.result?.arenaComparison" :class="job.result.arenaComparison.complete?'small':'warning'">{{job.result.arenaComparison.message}} 已比较 {{job.result.arenaComparison.done}} / {{job.result.arenaComparison.total}} 种组合。</p>
        <p v-if="job?.result?.arenaComparison?.commonWinner" class="small">在本次生成的候选中，第一队在全部已比较名次组合下均不差于其他队。此结论不覆盖尚未搜索的队伍。</p>
        <p v-if="job?.result?.scene.effectiveSongRules" class="small">本次三段任务：{{job.result.scene.effectiveSongRules.missions.map(missionName).join(' / ')}}。这是舞台任务，下面每张卡另外显示它自身的激奏技能。</p>
        <details v-for="(team,index) in shownTeams" :key="`${team.musicId ?? 0}-${team.members.join('-')}-${team.snaps.join('-')}`" class="panel team-result" :open="index<3">
          <summary>
            <Thumbnail v-if="team.musicId" class="result-song-cover" :src="songsById.get(team.musicId)?.thumbnail" alt="" :generation="state.imageGeneration" />
            <h3 :title="team.musicId ? songsById.get(team.musicId)?.originalTitle : undefined">{{teamTitle(team,index)}}</h3><span v-if="index>=3" class="small"> · {{['pt','items','challengePt'].includes(job?.params.goal??'')?payoutText(team,job?.params.goal):job?.params.goal==='power'?number(team.power)+' 综合力':scoreText(team)+' 分'}}</span>
          </summary>
          <div class="metrics"><div><span>综合力</span><strong>{{ number(team.power) }}</strong></div><div v-if="job?.params.mode!=='arena' && job?.params.goal!=='challengePt'"><span>{{job?.params.goal==='items'?'道具加成':'活动 PT 加成'}}</span><strong>{{ team.eventBonusPercent ?? '—' }}%</strong></div><div><span>{{ team.maxScore!=null ? '单次最高分 · 技能顺序最佳时' : team.missCases ? '最低情景均分' : team.arenaSummary?.worst ? (team.arenaSummary.complete?'全部组合最低平均估分':'已比较组合最低平均估分') : team.scoreInterval ? '平均估分区间' : '平均歌曲分数' }}</span><strong>{{ scoreText(team) }}</strong></div><div v-if="team.arenaSummary?.best"><span>已比较组合最高平均估分</span><strong>{{number(Math.floor(team.arenaSummary.best.lower))}} ～ {{number(Math.ceil(team.arenaSummary.best.upper))}}</strong></div>
            <template v-if="job?.params.mode!=='arena' && job?.params.mode!=='trial'">
              <div v-for="reward in payouts(team,job?.params.goal)" :key="reward.label">
                <span>{{ team.missCases ? '最低情景平均' : '预计每局' }}{{reward.label}}</span>
                <strong>{{ number(reward.value,2) }}</strong>
              </div>
            </template>
          </div>
          <p v-if="ratingText(team)" class="small">{{ratingText(team)}}<span v-if="team.maxScore!=null&&team.meanScore!=null"> · 平均分 {{number(team.meanScore,1)}}</span></p>
          <p v-if="team.missCases" class="small">断连复核 · {{ team.missCases.map(c => `${c.name} ${rankText(c.minRank,c.maxRank)}（${payoutText(c,job?.params.goal)}）`).join(' · ') }}</p>
          <div class="slots">
            <div v-for="(id,slot) in team.members" :key="slot" class="slot">
              <div class="slot-caption">位置 {{ slot+1 }} <span v-if="team.leaderId===id" class="leader">队长</span></div>
              <Thumbnail :src="card('members',id)?.thumbnail" :alt="card('members',id)?.name || `成员卡 ${id}`" :generation="state.imageGeneration" />
              <p class="character">{{ card('members',id)?.character || `成员 ${id}` }}</p><p>{{ card('members',id)?.name }}</p><p class="small">成员 #{{ id }} · {{ cultivation('members',id) }}</p>
              <p v-if="job?.params.mode==='arena'" class="small">激奏技能：{{gekisou('members',id)}}</p>
              <div class="snap"><span class="small">对应留影</span><Thumbnail v-if="team.snaps[slot] != null" :src="card('snaps',team.snaps[slot]!)?.thumbnail" :alt="card('snaps',team.snaps[slot]!)?.name || `留影 ${team.snaps[slot]}`" :generation="state.imageGeneration" /><p>{{ team.snaps[slot] == null ? '未装备' : card('snaps',team.snaps[slot]!)?.name }}</p><p class="small">{{ team.snaps[slot] == null ? '' : `留影 #${team.snaps[slot]} · ` }}{{ cultivation('snaps',team.snaps[slot]!) }}</p><p v-if="job?.params.mode==='arena'&&team.snaps[slot]!=null" class="small">激奏技能：{{gekisou('snaps',team.snaps[slot]!)}}</p></div>
            </div>
          </div>
        </details>
      </section>

      <section v-if="job?.result?.arenaComparison?.cases?.length" class="panel" aria-label="激奏名次组合比较"><details><summary>查看名次组合下的候选对比（{{job.result.arenaComparison.done}} / {{job.result.arenaComparison.total}}）</summary><p class="small">各列对应上方同一支队伍。分数为原引擎的平均估分或估分区间，不是名次概率加权。</p><div class="table-scroll"><table><thead><tr><th>各段名次</th><th v-for="(t,i) in shownTeams" :key="i">{{teamTitle(t,i)}}</th></tr></thead><tbody><tr v-for="r in job.result.arenaComparison.cases" :key="r.ranks.join('-')"><td>{{r.ranks.map(n=>`第${n}名`).join(' / ')}}</td><td v-for="(v,i) in r.scores" :key="i">{{number(Math.floor(v.lower))}} ～ {{number(Math.ceil(v.upper))}}</td></tr></tbody></table></div></details></section>
      <section v-if="job?.result?.songComparisons" class="panel" aria-label="歌曲比较"><h2>歌曲比较</h2>
        <p class="small">{{job.result.comparedCount}} / {{job.result.totalSongs}} 首已得到队伍。<span v-if="job.result.omittedSongs?.length"> 另有 {{job.result.omittedSongs.length}} 首没有所选难度的已验证谱面。</span></p>
        <div class="table-scroll"><table><thead><tr><th>歌曲 / 难度</th><th>{{ job.params.mode==='trial'?'单次最高分':job.params.missCount ? '最低情景均分' : '平均估分' }}</th><th v-if="job.params.mode!=='arena'&&!job.params.missCount">预计评级</th><th v-if="job.params.mode!=='arena'&&job.params.mode!=='trial'">{{ job.params.missCount ? '最低情景平均' : '预计每局' }}收益</th><th>搜索状态</th></tr></thead><tbody>
          <tr v-for="r in job.result.songComparisons" :key="r.scoreId">
            <td :title="songsById.get(r.musicId)?.originalTitle">{{songLabel(r)}}</td><td>{{r.bestTeam ? scoreText(r.bestTeam) : '尚未完成'}}</td><td v-if="job.params.mode!=='arena'&&!job.params.missCount">{{r.bestTeam?ratingText(r.bestTeam):'—'}}</td><td v-if="job.params.mode!=='arena'&&job.params.mode!=='trial'">{{payoutText(r.bestTeam,job.params.goal)}}</td>
            <td>{{r.error || (r.cannotBeatWinner ? '已证明不超过榜首' : r.comparisonKind==='rank' ? `初筛 · 每段第 ${job.result.screenRank} 名` : r.search?.optimality==='proven'&&r.search.completion==='Complete' ? '本曲卡池内最优' : r.comparisonKind==='allRanks' ? '已复核全部名次 · 未证明最优' : '当前候选 · 未证明最优')}}</td>
          </tr>
        </tbody></table></div>
      </section>

      <section v-if="history.length" class="panel" aria-label="比较不同队伍">
        <h2>比较不同队伍</h2><p class="small">最多同时比较三支；切换歌曲、活动或目标后可保留本次会话的结果。更新卡库会清空对比。</p>
        <div class="history"><label v-for="(h,index) in history" :key="h.id" class="check"><input type="checkbox" :checked="compareIds.includes(h.id)" @change="toggleComparison(h.id)">记录 {{ index+1 }} · {{ h.label }}</label></div>
        <div class="table-scroll"><table v-if="comparisons.length"><thead><tr><th scope="col">指标</th><th v-for="h in comparisons" :key="h.id" scope="col">{{ h.label }}</th></tr></thead><tbody>
          <tr><th scope="row">成员 / 队长</th><td v-for="h in comparisons" :key="h.id">{{ h.team.members.join(' / ') }}<br>队长 #{{ h.team.leaderId }}</td></tr>
          <tr><th scope="row">对应留影</th><td v-for="h in comparisons" :key="h.id">{{ h.team.snaps.map(i=>i??'空').join(' / ') }}</td></tr>
          <tr><th scope="row">综合力</th><td v-for="h in comparisons" :key="h.id">{{ number(h.team.power) }}</td></tr>
          <tr><th scope="row">活动加成</th><td v-for="h in comparisons" :key="h.id">{{ h.job.params.mode==='arena'||h.job.params.goal==='challengePt' ? '不适用' : (h.job.params.goal==='items'?'道具 ':'PT ')+h.team.eventBonusPercent+'%' }}</td></tr>
          <tr><th scope="row">歌曲分数</th><td v-for="h in comparisons" :key="h.id">{{ scoreText(h.team) }}{{h.job.params.mode==='trial'?'（单次最高）':'（平均）'}}</td></tr>
          <tr v-if="comparisons.some(h=>ratingText(h.team))"><th scope="row">预计评级</th><td v-for="h in comparisons" :key="h.id">{{ratingText(h.team)||'—'}}</td></tr>
          <tr><th scope="row">单局收益 · 模型预估</th><td v-for="h in comparisons" :key="h.id">{{ h.job.params.mode==='trial' ? '最高分目标不估算 PT' : h.job.params.mode==='arena' ? '不预测段位加分' : payoutText(h.team,h.job.params.goal) }}</td></tr>
          <tr><th scope="row">搜索状态</th><td v-for="h in comparisons" :key="h.id">{{ scopeLabel(h.job) }}</td></tr>
        </tbody></table></div>
      </section>
      <ModalDialog :open="infoOpen" title="游戏资料与说明" @close="infoOpen=false">
        <p>游戏资料校验通过后自动启用。点击账号更新或选择卡库文件后，卡库也会自动保存，不再逐项确认。新数据覆盖对应的手动修改，可撤销上次卡库更新。</p>
        <p>{{['checking','waiting'].includes(state.updates.phase)?state.updates.message:['current','updated'].includes(state.updates.phase)?'游戏资料已更新并通过检查。':state.updates.phase==='retained'?state.updates.message:'当前使用本机已保存的游戏资料。'}}</p>
        <p v-if="state.updates.updateKind==='sources-pending'" class="small">不是自动更新被关闭。两家公开资料站还没有提供一致版本，助手会先等 {{Math.round((state.updates.retryAfterSeconds ?? 300)/60)}} 分钟再检查，无需你确认或重新登录。新增内容通常会自动启用；新的计算规则仍需要助手适配。</p>
        <p v-if="state.updates.updateKind==='content-unpublished'" class="small">无需重新登录或导入卡库。助手仍会自动检查；资料站恢复公开后才能继续更新。当前只使用已保存的卡牌、歌曲和规则，不会把未取得的新内容当作已支持。</p>
        <button :disabled="checking||['checking','waiting'].includes(state.updates.phase)" @click="checkUpdates">检查资料更新</button>
        <details><summary>查看检查详情</summary><p class="small">{{state.updates.details || state.updates.message}}</p></details>
      <details class="notes" @toggle="loadImageStats"><summary>计算范围、数据来源与许可</summary>
        <ul><li v-for="notice in state.account.notices" :key="notice">{{ notice }}</li></ul>
        <p>缩略图来自 Haneoka 同版公开资源，仅按需缓存在本机；加载失败保留名称、养成和占位。游戏素材不随源码分发。</p>
        <p v-if="imageCache">图片缓存：{{ number(imageCache.bytes / 1024,1) }} KiB · {{ imageCache.files }} 张；上限 {{ imageCache.limitBytes / 1024 / 1024 }} MiB / {{ imageCache.limitFiles }} 张。</p><div class="editor-actions"><button :disabled="clearingImages" @click="clearImages">清理图片缓存</button><button @click="loadImageStats">刷新缓存占用</button></div><p v-if="imageMessage" role="status">{{ imageMessage }}</p>
        <dl><dt>数据区服</dt><dd>{{ catalog.sources.server }}</dd><dt>客户端 / 资源版本</dt><dd>{{ catalog.sources.clientVersion }} / {{ catalog.sources.resourceVersion }}</dd><dt>Master 版本</dt><dd>{{ catalog.sources.masterVersion }}</dd><dt>数据 SHA-256</dt><dd>{{ catalog.sources.datasetId }}</dd><dt>模型 SHA-256</dt><dd>{{ catalog.sources.modelSha256 }}</dd><dt>卡库修订</dt><dd>{{ state.account.revision }}</dd></dl>
        <p>{{ catalog.sources.licenseNote }}</p><p><a v-for="link in catalog.sources.links" :key="link.url" :href="link.url" target="_blank" rel="noopener noreferrer">{{ link.name }}</a></p>
      </details>
      </ModalDialog>
      <footer>卡库保存在本机 · 单局收益为模型预估</footer>
    </template>
  </main>
</template>
