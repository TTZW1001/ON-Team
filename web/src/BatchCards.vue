<script setup lang="ts">
import {ref,computed,onMounted,watch} from 'vue'
import {api} from './api'
type Card={id:number;name:string;character:string;rarity:number;owned:boolean}
type Kind='members'|'snaps'
const props=defineProps<{revision:string;disabled:boolean}>()
const emit=defineEmits<{changed:[];busy:[boolean]}>()
const kind=ref<Kind>('members'), action=ref<'add'|'edit'|'remove'>('add')
const items=ref<Record<Kind,Card[]>>({members:[],snaps:[]})
const search=ref(''),rarity=ref(''),selected=ref<number[]>([]),message=ref(''),busy=ref(false)
const revision=ref(''), fields=ref<Record<string,string>>({})
const labels:Record<string,string>={level:'等级',rank:'觉醒',awake:'特训',liveSkillLevel:'普通技能',gekisouSkillLevel:'激奏技能'}
const choices=computed(()=>[...new Set(items.value[kind.value].map(c=>c.rarity))].sort())
const rows=computed(()=>items.value[kind.value].filter(c=>c.owned===(action.value!=='add')&&(!rarity.value||String(c.rarity)===rarity.value)&&
  [c.name,c.character,'#'+c.id].join(' ').toLowerCase().includes(search.value.trim().toLowerCase())))
watch([action,kind],()=>{fields.value={};selected.value=[];search.value='';rarity.value='';message.value=''})
watch([search,rarity],()=>selected.value=[])
async function load(){
 try{const x=await api<{cards:Record<Kind,Card[]>;revision:string}>('cards',{});items.value=x.cards;revision.value=x.revision;selected.value=[]}
 catch(e){message.value=String(e)}
}
onMounted(load)
watch(()=>props.revision,load)
async function submit(data:Record<string,unknown>){
 if(busy.value||props.disabled||!revision.value)return
 busy.value=true;emit('busy',true)
 try{await api('cultivation',{...data,baseRevision:revision.value});message.value='已保存，可撤销。';await load();emit('changed')}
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
<fieldset class="batch" :disabled="disabled||busy">
 <div class="line">
 <select v-model="kind" aria-label="类型"><option value="members">成员</option><option value="snaps">留影</option></select>
 <select v-model="action" aria-label="批量操作"><option value="add">添加卡牌</option><option value="edit">批量养成</option><option value="remove">移除卡牌</option></select>
 <input v-model="search" type="search" placeholder="角色、卡名或 ID">
 <select v-model="rarity" aria-label="稀有度"><option value="">全部稀有度</option><option v-for="r in choices" :key="r" :value="String(r)">★ {{r}}</option></select>
 </div>
 <div class="line" v-if="action!=='remove'">
 <label v-for="key in (kind==='members'?Object.keys(labels):['level','rank'])" :key="key">{{kind==='snaps'&&key==='rank'?'突破':labels[key]}}
 <input type="number" :placeholder="action==='add'?'最低':'保留'" :value="fields[key]" @input="fields[key]=($event.target as HTMLInputElement).value"></label>
 </div>
 <div class="line">
 <button @click="selected=selected.length===rows.length?[]:rows.map(r=>r.id)">全选 / 清空</button>
 <button class="primary" :disabled="!selected.length" @click="apply">{{action==='add'?'添加':action==='edit'?'保存':'移除'}} {{selected.length}} 张</button>
 <button @click="backup">导出档案</button><button @click="($refs.file as HTMLInputElement).click()">导入档案</button><input style="display:none" ref="file" type="file" accept=".json" @change="restore">
 </div>
 <p v-if="message" role="status">{{message}}</p>
 <div class="choices"><label v-for="card in rows" :key="card.id"><input type="checkbox" v-model="selected" :value="card.id">
 <span><b>{{card.character}} · ★{{card.rarity}}</b><br>#{{card.id}} {{card.name}}</span></label></div>
 <p v-if="!rows.length">没有符合条件的卡牌</p>
</fieldset>
</template>
<style scoped>
.batch{border:0;padding:0;min-width:0}.line,.choices label{display:flex;align-items:center;gap:8px;flex-wrap:wrap;margin:10px 0}.line input[type=number]{width:76px;margin-left:4px}.line input[type=search]{flex:1;min-width:130px}
.batch button,.batch select,.batch input{font-size:14px;padding:7px 12px}.choices{display:grid;grid-template-columns:repeat(auto-fit,minmax(216px,1fr));gap:8px}
.choices label{border:1px solid var(--border);border-radius:12px;padding:10px;margin:0;cursor:pointer;font-size:13px;flex-wrap:nowrap}.choices label:has(:checked){border-color:currentColor}.choices input{width:auto;accent-color:currentColor}
.batch .line select{width:auto;min-width:96px;flex:0 1 auto}.batch .line input[type=search]{width:auto;flex:1}.batch .line label{display:flex;align-items:center;font-size:14px}.batch .choices input{width:auto;flex:none}
</style>