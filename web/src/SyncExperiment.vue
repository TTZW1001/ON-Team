<script setup lang="ts">
import { ref } from 'vue'
import { api } from './api'
export interface SyncState {id:string;status:string;message:string;canCommit:boolean;checks?:{name:string;value:string}[];componentVersion?:string;validation?:{ready:boolean;errors:unknown[];missing:unknown[]};preview?:{rows:{key:string;name:string;field:string;before:unknown;imported:unknown;conflict:boolean}[];added:{members:number;snaps:number};retained:{members:number;snaps:number};conflicts:number}}
const props=defineProps<{job:SyncState|null;busy:boolean}>()
const emit=defineEmits<{changed:[]}>()
const component=ref(''),scenario=ref('normal'),text=ref(''),fileName=ref(''),error=ref(''),submitting=ref(false)
async function start(){submitting.value=true;error.value='';try{await api('p5/start',{component:component.value,scenario:scenario.value,...(text.value?{text:text.value}:{})});emit('changed')}catch(e){error.value=(e as Error).message}finally{submitting.value=false}}
async function cancel(){await api('p5/cancel',{});emit('changed')}
async function probe(){submitting.value=true;error.value='';try{await api('p5/probe',{component:component.value});emit('changed')}catch(e){error.value=(e as Error).message}finally{submitting.value=false}}
async function file(e:Event){const f=(e.target as HTMLInputElement).files?.[0];if(!f)return;if(f.size>16*1024**2){error.value='快照超过大小限制';return}text.value=await f.text();fileName.value=f.name}
function display(v:unknown){if(v==null)return '未记录';return typeof v==='object'?JSON.stringify(v):String(v)}
</script>
<template>
  <section class="panel" aria-label="离线同步实验">
    <h2>本机导出组件检查（可选）</h2><p>更新卡库请使用上方“从 OtoNote 更新卡库”选择导出文件，无需运行以下实验。桌面直接登录尚未开放，不接受账号密码。</p>
    <label>本机上游组件文件夹<input v-model="component" :disabled="busy" placeholder="选择已下载并解压的 alpha.3 工具目录（复制文件夹地址）"></label>
    <p class="small">只校验并加载上游解码组件，不读取或复制 SDK 配置，不需要单独运行导出工具。</p>
    <button :disabled="busy||submitting||!component.trim()" @click="probe">检查本机导出组件（不登录）</button>
    <details><summary>保留的离线调试检查</summary>
    <label>离线检查场景<select v-model="scenario" :disabled="busy"><option value="normal">模拟版本协商与快照预览</option><option value="incompatible">模拟不支持的版本</option><option value="failure">模拟读取失败</option><option value="timeout">模拟响应超时（可取消）</option></select></label>
    <label>可选：已导出的原始快照 JSON<input type="file" accept=".json" :disabled="busy" @change="file"></label>
    <p class="small">{{ fileName ? `已选择 ${fileName}；仅在内存中处理` : '未选择时使用明确标记的合成测试资料，不代表你的游戏账号。' }}</p>
    <div class="editor-actions"><button :disabled="busy || submitting || !component.trim()" @click="start">开始离线同步检查</button><button v-if="job?.status==='running'" @click="cancel">取消同步检查</button><button v-if="text" :disabled="busy" @click="text='';fileName=''">清除快照选择</button></div>
    </details>
    <button v-if="job?.status==='running'" @click="cancel">取消组件任务</button>
    <p v-if="error" class="error" role="alert">{{ error }}</p>
    <template v-if="job"><p role="status">{{ job.message }}</p><progress v-if="job.status==='running'" aria-label="离线同步检查进行中"></progress>
      <dl v-if="job.checks"><template v-for="c in job.checks" :key="c.name"><dt>{{ c.name }}</dt><dd>{{ c.value }}</dd></template></dl>
      <template v-if="job.preview"><h3>同步差异预览（禁止应用）</h3><p>新增成员 {{ job.preview.added.members }} 张、留影 {{ job.preview.added.snaps }} 张；手动修订冲突 {{ job.preview.conflicts }} 项。未列出的旧卡继续保留。</p>
        <p class="small">{{ job.validation?.ready?'本机解释下的养成数值已通过原计算核心校验；这不代表来源兼容。':'部分养成数值尚需核对；保留原卡库。' }}</p>
        <div class="table-scroll"><table><thead><tr><th>项目</th><th>当前值</th><th>新观察值</th><th>处理</th></tr></thead><tbody><tr v-for="r in job.preview.rows.slice(0,40)" :key="r.key"><td>{{ r.name }} · {{ r.field }}</td><td>{{ display(r.before) }}</td><td>{{ display(r.imported) }}</td><td>{{ r.conflict?'手动值与读取值不同（仅预览）':'待来源验证后确认' }}</td></tr></tbody></table></div>
        <button disabled>来源证据不足，暂不能应用同步</button>
      </template>
    </template>
    <details><summary>以后真实登录前需了解</summary><p>后续才会加入桌面内账号输入。需确认当前版本和适用授权、先备份卡库并关闭游戏中的重要操作，再自行决定是否测试。登录可能挤掉游戏会话，验证码不支持，存在账号风控及条款风险；取消不能保证服务器会话已撤销。本实验没有真实登录入口。</p></details>
  </section>
</template>
