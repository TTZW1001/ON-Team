export interface Growth { id: number; level: number | null; rank: number | null; awake?: number | null; liveSkillLevel?: number | null; gekisouSkillLevel?: number | null }
export interface Card { id: number; name: string; character: string; rarity: number | null; thumbnail: string | null; gekisouSkills?: {id:number;mission:number|null}[] }
export interface Song { id: number; name: string; originalTitle: string; titles: string[]; phonetics: string[]; bandIds: number[]; bandName: string; aliasSource: string; thumbnail: string | null; difficulties: { scoreId: number; name: string; level: number }[] }
export interface GameEvent { freeItems?:boolean; challengeItems?:boolean; earnChallengePt?:boolean; challengeUnavailable?:number; trialUnavailable?:number; trialSupported?:boolean; trialSongs?:{trialMusicId:number;musicId:number}[]; id: number; name: string; start: string; end: string; supported: boolean; status: string; challengeSupported: boolean; challengeReason: string; challengeSongs: { challengeMusicId: number; musicId: number }[] }
export interface Team { maxScore?:number; meanRank?:number; maxRank?:number; rankRange?:{minimum:number;maximum:number}; members: number[]; snaps: (number | null)[]; leaderId: number; power: number; meanScore: number | null; scoreInterval?: {lower:number;upper:number}|null; estimatedItems?:number; estimatedReward?:number; estimatedPt?: number | null; eventBonusPercent?: number; objective?: number | null; musicId?:number;scoreId?:number;challengeMusicId?:number;arenaSummary?:{kind:string;complete:boolean;worst?:{lower:number;upper:number};best?:{lower:number;upper:number};worstRanks?:number[];bestRanks?:number[]}; missCases?:{name:string;meanScore:number;estimatedPt?:number;estimatedItems?:number; estimatedReward?:number;minRank:number;maxRank:number}[] }
export interface Search { completion: string; optimality: string; exitReason: string; elapsedMs: number; visited: number; nodes: number; teams: Team[]; proofScope: string }
export interface ArenaRule { id:number; leagueId:number; musicType:number; missions:number[]; startAt:number; endAt:number }
export interface ArenaLeague { id:number; bandId:number; name:string; current:ArenaRule|null; reason:string; songIds:number[]; scoreIds:number[] }
export interface Arena { supported:boolean; reason:string; leagues:ArenaLeague[]; rankOptions?:number[]; season?:{id:number;startAt:number;endAt:number}|null; clockVerified?:boolean }
export interface Params { goal: 'pt' | 'items' | 'challengePt' | 'power' | 'score'; musicId: number; scoreId: number; eventId: number; budgetMs: number; boost?: number; mode?: 'free' | 'challenge' | 'trial' | 'arena'; trialMusicId?: number; challengeMusicId?: number; challengeConsumption?: number; arenaLeagueId?:number; arenaRegulationId?:number; arenaRank?:number; difficulty?:string; compareSongs?:boolean; songBandId?:number|'all'; minLevel?:number; maxLevel?:number; scoreOverrides?:Record<number,'include'|'exclude'>; resultLimit?:3|10; arenaSkillPreference?:number; arenaAutoCompare?:boolean; arenaUnlimited?:boolean; perfectRate?:number; missCount?:number }
export interface SongComparison {musicId:number;scoreId:number;status:string;cannotBeatWinner?:boolean;comparisonKind:'standard'|'rank'|'allRanks';error?:string;bestTeam?:Team;search?:Search}
export interface Result { teams: Team[]; search: Search; scope: string; elapsedMs: number; songComparisons?:SongComparison[];comparedCount?:number;totalSongs?:number;rankCheckedCount?:number;screenRank?:number;omittedSongs?:{musicId:number;reason:string}[];arenaComparison?:{done:number;total:number;candidates:number;complete:boolean;message:string;commonWinner?:boolean;rankingCertified:boolean;cases?:{ranks:number[];scores:{lower:number;upper:number}[]}[]}; scene: { musicId: number; scoreId: number; eventId: number;effectiveSongRules?:{missions:number[];musicType:number} } }
export type CardPool = Record<'members'|'snaps', {eligible:number; excluded:{id:number;reason:string}[]}>
export interface Job { cardPool?:CardPool; id: string; status: string; phase: string; params: Params; cacheHit: boolean; search: Search | null; result: Result | null; partialTeams?: Team[]; notices: string[]; error?: string; elapsedMs: number; previousData?: boolean; songsReady?:number;songProgress?:{done:number;total:number;musicId:number;stage:'screen'|'refine';round:number};arenaProgress?:{done:number;total:number;candidates:number;stage:string} }
export interface Skills { normal: { id: number; level: number }[]; gekisou: { id: number; level: number }[] }
export interface Cultivation { canUndo: boolean; canRedo: boolean; modified: boolean; sourceSha256: string; history: { id: string; operation: string; at: string; changes: { kind: string; id: number; fields: Record<string, { before: number | boolean | null; after: number | boolean | null }> }[] }[] }
export interface EditRules { levels: number[]; ranks: number[]; caps: Record<string, number>; awake?: number[]; liveSkillLevel?: number[]; gekisouSkillLevel?: number[]; derivedSkills?: Record<string, Skills> }
export interface LibraryCard { card: Card; growth: Growth; original: Growth; rules: EditRules | null; excluded?: string|null }
export interface Instrument { id: number; name: string; bandId: number|null; growth: {id:number;owned:boolean|null;level:number|null}; original: {id:number;owned:boolean|null;level:number|null}; levels:number[]; bonuses:Record<string,{stat:string;basisPoints:number}|null> }
export interface Library {
  revision: string
  cultivation: Cultivation
  bands: { id:number; name:string }[]
  instruments: Instrument[]
  cards: { members: LibraryCard[]; snaps: LibraryCard[] }
  accountGrowth: {
    characters: { id:number; name:string; bandId:number|null; value:number|null; original:number|null }[]
    rankOptions: number[]
    totalRank: number|null
    derivedTotal: boolean
    rankBonuses: [number,number][]
    totalBonuses: [number,number][]
    tgw: { value:number|null; original:number|null; levels:number[]; powerBonusBp:Record<string,number> }
  }
}
export interface ImageCache { bytes: number; imageBytes: number; files: number; limitBytes: number; limitFiles: number; pending: number; generation: number }
export interface Account { pendingGrowth?:number; canUndoFileUpdate: boolean; fileUpdateUndoable: boolean; counts: { members: number; snaps: number }; revision: string; sourceRelease: string | null; validation: { cardPools?:{live:CardPool;arena:CardPool}; ready: boolean; missing: { path: string; message: string }[]; errors: { path: string; message: string }[] }; growth: { members: Growth[]; snaps: Growth[] }; vipRank: number | null; notices: string[]; cultivation: Cultivation; snapSkills: Record<string, Skills> }
export interface UpdateState { phase: string; message: string; revision: number;details?:string;updateKind?:string;retryAfterSeconds?:number }
export interface Clock { verified: boolean; note: string }
export interface ExportWatchState { enabled: boolean; folder: string; message: string; candidate: {id:string;name:string} | null }
export interface State { accountSync?: {status:string;message:string;localMatch?:boolean}|null; welcomePreviewAvailable?: boolean; experimental?: boolean; sync: import("./SyncExperiment.vue").SyncState | null; exportWatch: ExportWatchState; token: string; account: Account; job: Job | null; busy: boolean; datasetId: string; updates: UpdateState; clock: Clock; imageGeneration: number }
export interface Catalog { arena?: Arena; songs: Song[]; bands: { id: number; name: string }[]; boosts: { count: number; ptMultiplier: number; rewardMultiplier: number }[]; challengeOptions: { count: number; ptMultiplier: number; rewardMultiplier: number }[]; events: GameEvent[]; defaultEventId: number | null; clock: Clock; cards: { members: Record<string, Card>; snaps: Record<string, Card> }; sources: { server: string; datasetId: string; modelSha256: string; masterVersion: string; resourceVersion: string; clientVersion: string; simCommit: string; compatibility?:{missingCharts:number;omittedSongs?:number}; links: {name: string; url: string}[]; licenseNote: string } }
