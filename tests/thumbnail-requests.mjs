// Transport invariants only; no game arithmetic or external network.
import assert from 'node:assert/strict'
import fs from 'node:fs/promises'
import ts from '../web/node_modules/typescript/lib/typescript.js'

const source=await fs.readFile(new URL('../web/src/thumbnail-requests.ts',import.meta.url),'utf8')
const compiled=ts.transpileModule(source,{compilerOptions:{module:ts.ModuleKind.ESNext,target:ts.ScriptTarget.ES2022}}).outputText
const {thumbnailRequest}=await import('data:text/javascript;base64,'+Buffer.from(compiled).toString('base64'))
const original=globalThis.fetch
try {
  let active=0,peak=0,calls=0
  globalThis.fetch=async () => {
    calls++;peak=Math.max(peak,++active)
    return {status:200,headers:new Headers({'Content-Type':'image/png'}),
      blob:()=>new Promise(resolve=>setTimeout(()=>{active--;resolve(new Blob(['transport-only fixture']))},10))}
  }
  const results=await Promise.all(Array.from({length:12},()=>thumbnailRequest('/loopback-fixture',new AbortController().signal)))
  assert.equal(calls,12);assert.ok(peak<=2);assert.ok(results.every(r=>r.blob instanceof Blob))
  console.log('PASS: at most two image responses, including body reads, are active')
  const first=thumbnailRequest('/first',new AbortController().signal)
  const second=thumbnailRequest('/second',new AbortController().signal)
  const control=new AbortController()
  const cancelled=thumbnailRequest('/cancelled',control.signal).then(()=>assert.fail('queued request must abort'),e=>assert.equal(e.name,'AbortError'))
  control.abort();await Promise.all([first,second,cancelled]);assert.equal(calls,14)
  console.log('PASS: queued image request aborts without starting a fetch or leaking a slot')
  let stopped=false
  globalThis.fetch=async()=>({status:200,headers:new Headers({'Content-Type':'text/plain'}),body:{cancel:async()=>{stopped=true}}})
  const bad=await thumbnailRequest('/bad-fixture',new AbortController().signal)
  assert.equal(bad.blob,undefined);assert.ok(stopped)
  console.log('PASS: invalid image response is drained/cancelled and returned for fallback')
} finally {globalThis.fetch=original}
