declare global { interface Window { __TAURI_INTERNALS__?: {invoke<T>(command:string,args?:Record<string,unknown>):Promise<T>} } }
export const hasNativeAccount=()=>typeof window.__TAURI_INTERNALS__?.invoke==='function'
export function nativeAccount<T>(command:'account_status'|'account_read'|'account_cancel'|'account_forget',args?:Record<string,unknown>):Promise<T>{
  if(!hasNativeAccount())return Promise.reject(Error('请在桌面助手中使用账号更新'))
  return window.__TAURI_INTERNALS__!.invoke<T>(command,args)
}
