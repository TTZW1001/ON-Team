<script setup lang="ts">
import {computed,nextTick,onBeforeUnmount,onMounted,ref,watch} from 'vue'
import {hasNativeAccount,nativeAccount} from './native-account'
import {api} from './api'
import type {LibraryUpdated} from './library-types'
type NeedsData={needsDataUpdate:true;message:string;missingCards:Record<string,number>}
const props=defineProps<{disabled:boolean;empty:boolean;progress?:{status:string;message:string;localMatch?:boolean}|null}>()
const emit=defineEmits<{updated:[value:LibraryUpdated];notice:[message:string]}>()
const account=ref(''),password=ref(''),savedAccount=ref(''),hasPassword=ref(false),available=ref(false),vault=ref(false)
const preparing=ref(false),statusError=ref('')
const checking=ref(true),running=ref(false),cancelling=ref(false),error=ref(''),rememberAccount=ref(true),rememberPassword=ref(false)
const useSaved=computed(()=>hasPassword.value&&account.value===savedAccount.value&&!password.value)
const needsData=ref(false),updating=ref(false),updateMessage=ref('')
const feedback=ref<HTMLElement>()
watch([running,updating,error],async()=>{if(running.value||updating.value||error.value){await nextTick();feedback.value?.scrollIntoView({block:'nearest'})}})
const pendingData=computed(()=>needsData.value||props.progress?.status==='needs-data')
const busy=computed(()=>running.value||updating.value||preparing.value)
const canRead=computed(()=>available.value&&!checking.value&&!busy.value&&!props.disabled&&!!account.value&&(!!password.value||useSaved.value))
defineExpose({available,busy,canRead,useSaved})
let stopped=false,disposed=false
async function updateAndResume(localMatch=false){
  if(updating.value||disposed)return
  updating.value=true;stopped=false;error.value='';updateMessage.value='正在更新游戏资料，无需重新登录…'
  try{
    if(!localMatch){
      await checkData()
      if(stopped)return
    }
    updateMessage.value='正在使用本机资料匹配卡库…'
    const result=await api<LibraryUpdated|NeedsData>('account-sync/resume',{})
    if(stopped)return
    if('needsDataUpdate' in result)throw Error('本机资料暂无法匹配全部卡牌，请稍后更新游戏资料。原卡库没有改变。')
    needsData.value=!!result.skipped.length;emit('updated',result)
  }catch(e){if(!stopped)error.value=e instanceof Error?e.message:'资料更新未完成，原卡库没有改变。'}
  finally{updating.value=false;updateMessage.value=''}
}
async function checkData(){
    let current=await api<{phase:string;message:string}>('updates/check',{})
    const end=performance.now()+110000
    while(['checking','waiting'].includes(current.phase)){
      if(stopped)return
      if(performance.now()>end)throw Error('资料更新用时较长，请稍后再点“更新资料并继续”。无需重新登录。')
      await new Promise(resolve=>setTimeout(resolve,500))
      current=(await api<{updates:{phase:string;message:string}}>('state')).updates
    }
    if(stopped)return
    if(!['updated','current'].includes(current.phase))throw Error(current.message||'资料未更新，已保留原卡库。')
}
async function load(auto=true){
  checking.value=true;statusError.value=''
  try {
    const s=await nativeAccount<{available:boolean;account:string|null;hasSavedPassword:boolean;vaultAvailable:boolean}>('account_status')
    if(!s.available && auto && !disposed){
      preparing.value=true
      try{
        await api('component',{automatic:true})
        if(!disposed)await load(false)
      }catch(e){statusError.value=e instanceof Error?e.message:'登录组件准备失败，请重试。'}
      finally{preparing.value=false}
      return
    }
    available.value=s.available;vault.value=s.vaultAvailable;account.value=s.account||'';savedAccount.value=account.value;hasPassword.value=s.hasSavedPassword;rememberPassword.value=s.hasSavedPassword
   }catch(e){
    available.value=false
    statusError.value=typeof e==='string' && e.includes('组件文件不完整') ? e : '暂时无法检查登录状态，请重试或重新打开桌面程序。'
  }finally{checking.value=false}
}
const componentPath=ref('')
async function configure(){
 checking.value=true;error.value=''
 try{
   const result=await api<{message:string}>('component',{path:componentPath.value})
   componentPath.value='';await load(false);emit('notice',result.message)
 }catch(e){error.value=String(e)}
 finally{checking.value=false}
}
async function read(){
  if(running.value||updating.value||props.disabled)return
  running.value=true;cancelling.value=false;error.value=''
  let secret=password.value;password.value=''
  try {
    const pending=nativeAccount<{preview:LibraryUpdated|NeedsData;notice:string|null}>('account_read',{input:{account:account.value,password:secret,useSaved:useSaved.value&& !secret,rememberAccount:rememberAccount.value,rememberPassword:rememberPassword.value,consent:true}})
    secret=''
    const result=await pending
    if(disposed)return
    if(result.notice)emit('notice',result.notice)
    if('needsDataUpdate' in result.preview){needsData.value=true;running.value=false;await load();await updateAndResume()}
    else {needsData.value=!!result.preview.skipped.length;await load();emit('updated',{...result.preview,message:result.preview.message+(result.notice?' '+result.notice:'')})}
  }catch(e){error.value=typeof e==='string'?e:(e as Error).message||'读取未完成，卡库没有改变。'}
  finally{secret='';password.value='';running.value=false;cancelling.value=false}
}
async function cancel(){if(updating.value){stopped=true;error.value='已停止继续导入。公开资料检查可能仍在后台完成，卡库没有改变。';return}cancelling.value=true;try{await nativeAccount('account_cancel')}catch{error.value='取消未完成，请关闭助手以停止读取。'}}
async function forget(){try{await nativeAccount('account_forget');password.value='';hasPassword.value=false;savedAccount.value='';rememberPassword.value=false;error.value='已清除保存的登录信息。'}catch(e){error.value=String(e)}}
onMounted(()=>{if(hasNativeAccount())void load();else {checking.value=false;statusError.value='请在 ON-Team 桌面程序中登录。'}})
onBeforeUnmount(()=>{disposed=true;stopped=true;password.value='';if(running.value)nativeAccount('account_cancel').catch(()=>undefined)})
</script>
<template>
  <section class="library-account" aria-label="登录更新卡库">
    <p v-if="!empty" class="small">同步会覆盖对应的手动修改，未读取的养成保留。</p>
    <p v-if="checking" role="status">{{ preparing ? '正在从 GitHub 获取并校验登录配置，首次使用需要联网…' : '正在准备账号更新…' }}</p>
    <template v-else-if="available">
      <form id="library-login-form" @submit.prevent="read" autocomplete="off"><fieldset :disabled="updating" class="account-fields">
        <label>港澳台服账号邮箱<input v-model="account" type="email" maxlength="320" autocomplete="off" required :disabled="running||disabled"></label>
        <label>密码<input v-model="password" type="password" maxlength="4096" autocomplete="off" :placeholder="useSaved?'已安全保存，留空即可更新':'输入游戏账号密码'" :required="!useSaved" :disabled="running||disabled"></label>
        <div class="account-remember"><label class="check"><input type="checkbox" v-model="rememberAccount" :disabled="running||!vault" @change="!rememberAccount&&(rememberPassword=false)">记住账号</label><label class="check"><input type="checkbox" v-model="rememberPassword" :disabled="running||!vault" @change="rememberPassword&&(rememberAccount=true)">记住密码（由 Windows 安全保存）</label></div>
        <p class="small">读取可能让游戏端退出登录。不会进行演出或消耗道具；失败后不会自动重试。</p>
        <button v-if="hasPassword||savedAccount" type="button" :disabled="running" @click="forget">清除登录信息</button>
      </fieldset></form>
    </template>
    <div v-else-if="statusError" role="alert">{{ statusError }} <button v-if="hasNativeAccount()" @click="load()">重试</button></div>
    <p v-else>暂时无法载入渠道配置。<button @click="load()">重新获取</button></p>
    <details v-if="!checking && hasNativeAccount()"><summary>配置与校验登录组件</summary>
    <p class="small">可选填已有渠道配置文件或导出工具目录。校验不会登录账号。</p>
    <input v-model="componentPath" aria-label="SDK 文件路径" placeholder="SDK 文件或目录路径" :disabled="checking||busy">
    <button :disabled="checking||busy||(!available&&!componentPath.trim())" @click="configure">{{ componentPath.trim()?'校验并保存':'校验本机组件' }}</button></details>
    <div ref="feedback"><div v-if="running" role="status"><p>{{cancelling?'正在取消…':progress?.status==='running'?progress.message:'正在准备读取账号…'}}</p><progress aria-label="正在读取账号"></progress><button :disabled="cancelling||!!progress?.message.includes('保存卡库')" @click="cancel">取消读取</button></div>
    <div v-if="updating" role="status"><p>{{updateMessage}}</p><progress aria-label="正在更新游戏资料"></progress><button @click="cancel">停止继续导入</button></div>
    <p v-if="error" class="warning" role="alert">{{error}}</p>
    <button v-if="pendingData&&!running&&!updating" :disabled="disabled" @click="updateAndResume(progress?.localMatch)">{{ progress?.localMatch ? '用本机资料重新匹配（无需登录）' : '更新资料并继续（无需重新登录）' }}</button>
    </div>
  </section>
</template>
