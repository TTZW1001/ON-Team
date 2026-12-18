<script setup lang="ts">
import {ref,computed,onMounted,watch} from 'vue'
import {api} from './api'
import Thumbnail from './Thumbnail.vue'
import ModalDialog from './ModalDialog.vue'
type Card={thumbnail?:string|null;id:number;name:string;character:string;rarity:number;owned:boolean}
type Kind='members'|'snaps'
const props=defineProps<{revision:string;disabled:boolean;imageGeneration:number;pageSize:number}>()
const emit=defineEmits<{changed:[];busy:[boolean]}>()
const page=ref(0), editing=ref(false), file=ref<HTMLInputElement>()
const kind=ref<Kind>('members'), action=ref<'add'|'edit'|'remove'>('add')
const items=ref<Record<Kind,Card[]>>({members:[],snaps:[]})
const search=ref(''),rarity=ref(''),selected=ref<number[]>([]),message=ref(''),busy=ref(false)
const revision=ref(''), fields=ref<Record<string,string|number>>({})
const labels:Record<string,string>={level:'等级',rank:'觉醒',awake:'特训',liveSkillLevel:'普通技能',gekisouSkillLevel:'激奏技能'}
const choices=computed(()=>[...new Set(items.value[kind.value].map(c=>c.rarity))].sort())
const rows=computed(()=>items.value[kind.value].filter(c=>c.owned===(action.value!=='add')&&(!rarity.value||String(c.rarity)===rarity.value)&&
  [c.name,c.character,'#'+c.id].join(' ').toLowerCase().includes(search.value.trim().toLowerCase())))
const pageCount=computed(()=>Math.max(1, Math.ceil(rows.value.length/props.pageSize)))
const visible=computed(()=>rows.value.slice(page.value*props.pageSize,(page.value+1)*props.pageSize))
const verb=computed(()=>({add:'添加',edit:'修改',remove:'移除'})[action.value])
function choose(e: Event){
 const menu=e.target as HTMLSelectElement
 const value=menu.value
 if(value==='backup')void backup()
 else if(value==='restore')file.value?.click()
 else action.value=value as typeof action.value
 menu.value=action.value
}
function proceed(){
 if(!selected.value.length)return
 if(action.value==='remove')apply()
 else {fields.value={};message.value='';editing.value=true}
}
function cancel(){
 if(!Object.values(fields.value).some(v=>v!=='')||confirm('放弃尚未保存的养成修改？'))editing.value=false
}
defineExpose({page,pageCount,selected,verb,proceed})
watch(pageCount,n=>page.value=Math.min(page.value,n-1))
watch([action,kind,search,rarity],()=>{page.value=0;selected.value=[];message.value=''})
watch([action,kind],()=>{fields.value={};search.value='';rarity.value=''})
let request=0
async function load(){
 const current=++request
 try{
   const result=await api<{cards:Record<Kind,Card[]>;revision:string}>('cards',{})
   if(current!==request)return
   items.value=result.cards
   revision.value=result.revision
   selected.value=[]
 }catch(e){if(current===request)message.value=String(e)}
}
onMounted(load)
watch(()=>props.revision,v=>{if(v!==revision.value){editing.value=false;message.value='';void load()}})
async function submit(data:Record<string,unknown>){
 if(busy.value||props.disabled||!revision.value)return
 busy.value=true;emit('busy',true)
 try{await api('cultivation',{...data,baseRevision:revision.value});editing.value=false;message.value='已保存，可撤销。';await load();emit('changed')}
 catch(e){message.value=String(e)}
 finally{busy.value=false;emit('busy',false)}
}
function apply(){
 const values=Object.fromEntries(Object.entries(fields.value).filter(([,v])=>v!=='').map(([k,v])=>[k,Number(v)]))
 if(action.value==='edit'&&!Object.keys(values).length){message.value='请填写要修改的项目';return}
 if(action.value==='remove'&&!confirm('移除选中的 '+selected.value.length+' 张卡牌？'))return
 void submit({operation:'batch',kind:kind.value,action:action.value,ids:selected.value,fields:values})
}
async function backup(){
 try{const data=await api('archive',{});const a=document.createElement('a')
 a.href=URL.createObjectURL(new Blob([JSON.stringify(data)],{type:'application/json'}));a.download='ON-Team-'+new Date().toISOString().slice(0,10)+'.json';a.click();setTimeout(()=>URL.revokeObjectURL(a.href),30000)}
 catch(e){message.value=String(e)}
}
async function restore(e:Event){
 const input=e.target as HTMLInputElement,file=input.files?.[0];input.value=''
 if(!file)return
 if(file.size>16*1024*1024){message.value='档案超过 16 MiB';return}
 if(confirm('用此 ON-Team 档案替换当前卡库和养成？可撤销。'))await submit({operation:'archive',text:await file.text()})
}
</script>
<template>
  <div class="library-filters library-batch-filters">
    <label>卡牌种类<select v-model="kind" :disabled="disabled">
      <option value="members">成员卡</option><option value="snaps">留影</option>
    </select></label>
    <label>查找卡牌<input v-model="search" type="search" placeholder="名称、角色或 ID" :disabled="disabled"></label>
    <label>稀有度<select v-model="rarity" :disabled="disabled">
      <option value="">全部</option><option v-for="star in choices" :key="star" :value="String(star)">★ {{ star }}</option>
    </select></label>
    <label>管理<select :value="action" :disabled="disabled" @change="choose">
      <option value="add">添加卡牌</option><option value="edit">批量养成</option><option value="remove">移除卡牌</option>
      <optgroup label="ON-Team 档案"><option value="backup">导出档案</option><option value="restore">导入档案</option></optgroup>
    </select></label>
    <input hidden ref="file" type="file" accept=".json" @change="restore">
  </div>
  <div class="library-selection">
    <label class="check"><input type="checkbox" :disabled="disabled || !rows.length" :checked="!!rows.length && selected.length===rows.length"
      :indeterminate="!!selected.length && selected.length<rows.length"
      @change="selected=selected.length===rows.length?[]:rows.map(r=>r.id)">全选筛选结果 · {{ rows.length }} 张</label>
    <span class="small" role="status" v-if="message && !editing">{{ message }}</span>
  </div>
  <div class="library-card-list">
    <label v-for="card in visible" :key="kind+card.id" class="library-owned library-choice">
      <Thumbnail :src="card.thumbnail" :alt="card.name" :generation="imageGeneration" />
      <span class="library-card-info">
        <span class="small">{{card.character || '留影'}}</span>
        <strong>{{card.name}}</strong>
        <span class="small">★ {{card.rarity}} · #{{card.id}}</span>
      </span>
      <input type="checkbox" v-model="selected" :value="card.id" :disabled="disabled">
    </label>
  </div>
  <p v-if="!rows.length && revision" class="small">没有符合条件的卡牌</p>
  <ModalDialog :open="editing" layout="card-edit" :title="verb+' '+selected.length+' 张'+(kind==='members'?'成员卡':'留影')" :busy="busy" @close="cancel">
    <form id="batch-growth" @submit.prevent="apply">
      <p class="small">{{action==='add'?'留空使用每张卡的最低等级。':'留空保留原有养成。'}}</p>
      <div class="library-card-fields">
        <label v-for="key in (kind==='members'?Object.keys(labels):['level','rank'])" :key="key">{{kind==='snaps'&&key==='rank'?'突破':labels[key]}}
          <input type="number" step="1" :disabled="busy" v-model="fields[key]" :placeholder="action==='add'?'最低':'保留'">
        </label>
      </div>
      <p v-if="message" class="error" role="alert">{{message}}</p>
    </form>
    <template #footer>
      <button :disabled="busy" @click="cancel">取消</button>
      <button :disabled="busy || disabled" type="submit" form="batch-growth" class="primary">{{action==='add'?'确认添加':'保存'}}</button>
    </template>
  </ModalDialog>
</template>
