<script setup lang="ts">
import {computed,onMounted,ref,watch} from 'vue'
import {api} from './api'
import type {Account,ExportWatchState} from './types'
import type {LibraryUpdated} from './library-types'
const props=defineProps<{account:Account;watchState:ExportWatchState;disabled:boolean}>()
const emit=defineEmits<{changed:[];busy:[value:boolean]}>()
const busy=ref(false),message=ref(''),error=ref(''),folder=ref(''),latest=ref<LibraryUpdated>()
const picker=ref<HTMLInputElement>()
const fileName=ref(''),fileStatus=ref('')
const blocked=computed(()=>busy.value||props.disabled)
watch(busy,v=>emit('busy',v))
async function operation(action:()=>Promise<void>){
  if(busy.value)return
  busy.value=true;error.value='';message.value=''
  try{await action();return true}catch(e){error.value=(e as Error).message;return false}finally{busy.value=false}
}
function applied(result:LibraryUpdated){latest.value=result;message.value=result.message;emit('changed')}
onMounted(()=>operation(async()=>{const result=await api<LibraryUpdated|null>('library-updates/welcome-update',{});if(result)applied(result)}))
async function fileChanged(e:Event){
  const input=e.target as HTMLInputElement,file=input.files?.[0];if(!file)return
  fileName.value=file.name;fileStatus.value='正在校验并导入…'
  const ok=await operation(async()=>{
    if(file.size>16*1024*1024)throw Error('请选择不超过 16 MiB 的卡库 JSON')
    const text=new TextDecoder('utf-8',{fatal:true,ignoreBOM:true}).decode(await file.arrayBuffer())
    applied(await api<LibraryUpdated>('library-updates/apply',{text,name:file.name}))
  });fileStatus.value=ok?'导入完成':'导入失败';input.value=''
}
async function monitor(enabled:boolean){await operation(async()=>{await api('library-updates/watch',{enabled,folder:folder.value,consent:true});emit('changed');message.value=enabled?'已开启。此文件夹的新卡库导出会自动检查并保存。':'自动更新已停止。'})}
async function undo(){
  await operation(async()=>{
    const r=await api<{message:string}>('library-updates/undo',{baseRevision:props.account.revision})
    if(fileStatus.value==='导入完成')fileStatus.value='已撤销导入'
    latest.value=undefined;message.value=r.message;emit('changed')
  })
}
defineExpose({undo})
function display(v:unknown):string{
  if(v==null)return '未记录'
  if(typeof v!=='object')return String(v)
  const r=v as Record<string,unknown>
  if('owned' in r)return r.owned===false?'未拥有':r.owned===true?'已拥有 · 等级 '+r.level:'未记录'
  if('value' in r)return String(r.value)
  const names:Record<string,string>={level:'等级',rank:'awake' in r?'觉醒星数':'留影突破',awake:'特训',liveSkillLevel:'普通技能',gekisouSkillLevel:'激奏技能'}
  return Object.entries(names).filter(([k])=>r[k]!=null).map(([k,n])=>n+' '+r[k]).join(' · ')
}
</script>
<template>
  <section class="library-import" aria-label="导入卡库文件">
    <div class="library-file-picker">
      <button type="button" class="primary" :disabled="blocked" @click="picker?.click()">选择卡库文件</button>
      <input ref="picker" hidden type="file" accept=".json,application/json" :disabled="blocked" @change="fileChanged">
      <span v-if="fileName" class="library-file-name" :title="fileName">{{ fileName }}</span>
      <span class="small" role="status">{{ fileStatus || '尚未选择文件' }}</span>
    </div>
    <p class="small">选择 JSON 后自动校验并合并，文件中的养成覆盖对应的手动修改，未列出的养成保留。</p>
    <p v-if="error" class="error" role="alert">{{error}}</p><p v-if="message" role="status">{{message}}</p>
    <details v-if="latest"><summary>查看本次变化（已自动保存）</summary>
      <p>新增 {{latest.changes.added.members}} 张成员、{{latest.changes.added.snaps}} 张留影；{{latest.changes.conflicts}} 项手动修改已被文件覆盖。</p>
      <div class="table-scroll"><table><thead><tr><th>项目</th><th>更新前</th><th>读取到</th><th>处理</th></tr></thead><tbody>
        <tr v-for="r in latest.changes.rows" :key="r.key"><td>{{r.character}} {{r.name}} · {{r.field}}</td><td>{{display(r.before)}}</td><td>{{display(r.imported)}}</td><td>{{r.conflict?'已采用文件值':'已更新'}}</td></tr>
      </tbody></table></div>
    </details>
    <details class="watch-folder"><summary>自动更新下载的卡库（可选）</summary>
      <p class="small">只监测指定本机文件夹的新卡库 JSON，下载完成并通过检查后自动更新。已有文件不会读取，关闭程序后停止。</p>
      <template v-if="!watchState.enabled"><label>下载文件夹地址<input v-model="folder" :disabled="blocked" placeholder="从文件资源管理器复制下载文件夹地址"></label><button :disabled="blocked||!folder.trim()" @click="monitor(true)">开启自动更新</button></template>
      <template v-else><p class="small">{{watchState.folder}}</p><button :disabled="busy" @click="monitor(false)">停止自动更新</button></template>
      <p role="status" class="small">{{watchState.message}}</p>
    </details>
    <p v-if="account.canUndoFileUpdate&&!account.fileUpdateUndoable" class="small">更新后还有手动修改，请先撤销这些修改，再撤销卡库更新。</p>
    <p class="small">资料不兼容或养成数值无效时会保留原卡库并提示原因。所有卡库数据只保存在本机。</p>
  </section>
</template>
