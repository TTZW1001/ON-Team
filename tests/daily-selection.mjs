// Public real catalogue only. No game arithmetic or account fixtures.
import assert from 'node:assert/strict'
import fs from 'node:fs/promises'
import ts from '../web/node_modules/typescript/lib/typescript.js'
const source=await fs.readFile(new URL('../web/src/selection-memory.ts',import.meta.url),'utf8')
const compiled=ts.transpileModule(source,{compilerOptions:{module:ts.ModuleKind.ESNext,target:ts.ScriptTarget.ES2022}}).outputText
const {chooseDifficulty,rememberSelection,restoreSelection}=await import('data:text/javascript;base64,'+Buffer.from(compiled).toString('base64'))
const c=JSON.parse(await fs.readFile(process.argv[2],'utf8'))
const song=c.songs.find(s=>s.difficulties.some(d=>d.name==='EXPERT'))
const base={mode:'free',goal:'pt',musicId:song.id,scoreId:song.difficulties[0].scoreId,eventId:c.events.find(e=>e.supported).id,boost:0,budgetMs:10000}
assert.equal(chooseDifficulty(song.difficulties).name,'EXPERT')
const defaulted=restoreSelection(c,{},base)
assert.equal(song.difficulties.find(d=>d.scoreId===defaulted.params.scoreId).name,'EXPERT')
for(const name of ['HARD','EXPERT']){
 const scoreId=song.difficulties.find(d=>d.name===name).scoreId
 const saved=rememberSelection({}, {...base,scoreId,difficulty:name})
 assert.equal(restoreSelection(c,JSON.parse(JSON.stringify(saved)),base).params.scoreId,scoreId)
 const next=c.songs.find(s=>s.id!==song.id&&s.difficulties.some(d=>d.name===name))
 assert.equal(chooseDifficulty(next.difficulties,name).name,name)
}
const filters={...base,songBandId:'all',compareSongs:true,minLevel:22,maxLevel:26,
  scoreOverrides:{10000103:'exclude',10000203:'include'}}
const reloaded=restoreSelection(c,JSON.parse(JSON.stringify(rememberSelection({},filters))),base).params
for(const key of ['songBandId','minLevel','maxLevel','scoreOverrides'])assert.deepEqual(reloaded[key],filters[key])
const event=c.events.find(e=>e.challengeSupported)
const saved=rememberSelection({}, {...base,mode:'challenge',compareSongs:true,difficulty:'EXPERT',challengeConsumption:c.challengeOptions.at(-1).count})
const restored=restoreSelection(c,saved,{...base,eventId:event.id})
assert.equal(restored.params.compareSongs,true);assert.equal(restored.params.difficulty,'EXPERT');assert.equal(restored.params.challengeConsumption,saved.challengeConsumption)
console.log('PASS: EXPERT default, difficulty on song change, stored HARD/EXPERT, comparison mode and CP restoration')
