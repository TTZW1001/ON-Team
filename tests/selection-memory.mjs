// Restore choices using published catalogue options, without any game arithmetic.
import assert from 'node:assert/strict'
import fs from 'node:fs/promises'
import ts from '../web/node_modules/typescript/lib/typescript.js'
const source=await fs.readFile(new URL('../web/src/selection-memory.ts',import.meta.url),'utf8')
const compiled=ts.transpileModule(source,{compilerOptions:{module:ts.ModuleKind.ESNext,target:ts.ScriptTarget.ES2022}}).outputText
const {rememberSelection,restoreSelection}=await import('data:text/javascript;base64,'+Buffer.from(compiled).toString('base64'))
// A real catalog response captured by the GUI verification is passed by its runner.
const catalog=JSON.parse(await fs.readFile(process.argv[2],'utf8'))
const song=catalog.songs.find(s=>s.difficulties.length>1)??catalog.songs[0]
const boost=catalog.boosts.at(-1).count
const base={musicId:song.id,scoreId:song.difficulties[0].scoreId,eventId:catalog.defaultEventId??catalog.events[0].id,mode:'free',goal:'pt',budgetMs:10000,boost:catalog.boosts[0].count}
const saved={musicId:song.id,scoreId:song.difficulties.at(-1).scoreId,mode:'free',goal:'score',boost,budgetMs:3000}
const restored=restoreSelection(catalog,saved,base)
assert.equal(restored.params.scoreId,saved.scoreId);assert.equal(restored.params.goal,'score');assert.equal(restored.params.boost,boost)
const stale=restoreSelection(catalog,{...saved,musicId:900000000,scoreId:900000001,boost:900000002},base)
assert.ok(catalog.songs.some(s=>s.id===stale.params.musicId));assert.ok(stale.notices.length>=2)
const fallback=catalog.songs[0].difficulties[0]
const switched=restoreSelection(catalog,{...saved,musicId:900000000,scoreId:900000001,difficulty:fallback.name},base)
assert.equal(switched.params.scoreId,fallback.scoreId)
assert.equal(switched.notices.length,1)
assert.match(switched.notices[0],/歌曲/)
const unavailable=restoreSelection(catalog,{...saved,difficulty:'UNAVAILABLE'},base)
assert.ok(unavailable.notices.some(n=>n.includes('难度')))
const event=catalog.events.find(e=>e.challengeSupported && e.challengeSongs.length)
assert.ok(event)
const cp=catalog.challengeOptions.at(-1).count
const memory=rememberSelection(saved,{...base,mode:'challenge',challengeConsumption:cp,boost:undefined})
assert.equal(memory.boost,boost);assert.equal(memory.challengeConsumption,cp)
const challenge=restoreSelection(catalog,{...memory,goal:'power'},{...base,eventId:event.id})
assert.equal(challenge.params.mode,'challenge');assert.equal(challenge.params.goal,'pt');assert.equal(challenge.params.challengeConsumption,cp)
assert.ok(event.challengeSongs.some(s=>s.musicId===challenge.params.musicId));assert.equal(challenge.params.boost,undefined)
const free=restoreSelection(catalog,{...memory,mode:'free'},base)
assert.equal(free.params.boost,boost);assert.equal(free.params.challengeConsumption,undefined)
console.log('PASS: real-catalog restoration, stale-value checks, separate Boost/CP memory and challenge goal compatibility')
