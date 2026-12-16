// Keep loopback image requests below the browser connection limit, leaving room
// for state/cancel calls. A slot includes reading the response body.
interface ImageReply { status: number; blob?: Blob; retryAfterMs?: number }
interface Pending { run: () => Promise<void>; abort: () => void; signal: AbortSignal }
const waiting: Pending[] = []
let active = 0
function pump() {
  while (active < 2 && waiting.length) {
    const item = waiting.shift()!
    item.signal.removeEventListener('abort',item.abort)
    if (item.signal.aborted) { item.abort(); continue }
    active++
    void item.run().finally(() => { active--; pump() })
  }
}
export function thumbnailRequest(src: string, signal: AbortSignal): Promise<ImageReply> {
  return new Promise((resolve,reject) => {
    if (signal.aborted) { reject(new DOMException('Aborted','AbortError')); return }
    if (waiting.length >= 48) { reject(new Error('Thumbnail queue busy')); return }
    const item: Pending = {
      signal,
      abort() { const i=waiting.indexOf(item); if (i>=0) waiting.splice(i,1); reject(new DOMException('Aborted','AbortError')) },
      async run() {
        try {
          const response = await fetch(src,{signal,cache:'no-store'})
          if (response.status === 202) { const body=await response.json(); resolve({status:202,retryAfterMs:body.retryAfterMs}) }
          else if (response.status === 200 && response.headers.get('Content-Type') === 'image/png') resolve({status:200,blob:await response.blob()})
          else { await response.body?.cancel(); resolve({status:response.status}) }
        } catch (e) { reject(e) }
      },
    }
    signal.addEventListener('abort',item.abort,{once:true});waiting.push(item);pump()
  })
}
