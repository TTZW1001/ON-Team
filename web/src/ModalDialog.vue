<script setup lang="ts">
import { nextTick,onBeforeUnmount,ref,watch } from 'vue'
const props=defineProps<{open:boolean;title:string;busy?:boolean;layout?:'library'|'card-edit'}>()
const emit=defineEmits<{close:[]}>()
const dialog=ref<HTMLDialogElement>()
const content=ref<HTMLElement>()
const closing=ref(false)
let timer:ReturnType<typeof setTimeout>|undefined,previous:HTMLElement|null=null,overflow=''
function requestClose(){if(!props.busy)emit('close')}
function finishClose(){
  dialog.value?.close()
  closing.value=false
  document.body.style.overflow=overflow
  if(previous?.isConnected)previous.focus(props.layout ? {preventScroll:true} : undefined)
}
watch(()=>props.open,async open=>{
  clearTimeout(timer)
  if(open){
    closing.value=false;await nextTick()
    if(dialog.value&&!dialog.value.open){previous=document.activeElement as HTMLElement;overflow=document.body.style.overflow;document.body.style.overflow='hidden';dialog.value.showModal()}
  }else if(dialog.value?.open){
    if(props.layout){finishClose();return}
    closing.value=true
    timer=setTimeout(finishClose,matchMedia('(prefers-reduced-motion: reduce)').matches?0:150)
  }
},{immediate:true})
onBeforeUnmount(()=>{clearTimeout(timer);if(dialog.value?.open){dialog.value.close();document.body.style.overflow=overflow}})
defineExpose({scrollToTop(){if(content.value)content.value.scrollTop=0}})
</script>
<template>
  <dialog ref="dialog" class="app-dialog" :class="{'is-closing':closing,[`app-dialog--${layout}`]:layout}" :aria-label="title" @cancel.prevent="requestClose" @click="e=>{if(e.target===dialog)requestClose()}">
    <div class="modal-card"><header class="modal-header"><h2>{{title}}</h2><button class="modal-close" :disabled="busy" aria-label="关闭弹窗" @click="requestClose">×</button></header>
      <slot name="navigation" />
      <div ref="content" class="modal-content"><slot v-if="open||closing" /></div><footer class="modal-footer"><slot name="footer"><button :disabled="busy" @click="requestClose">完成</button></slot></footer>
    </div>
  </dialog>
</template>
