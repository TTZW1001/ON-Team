<script setup lang="ts">
import { computed, nextTick, ref, watch } from 'vue'
import AccountLogin from './AccountLogin.vue'
import LibraryEditor from './LibraryEditor.vue'
import LibraryTabs from './LibraryTabs.vue'
import LibraryUpdate from './LibraryUpdate.vue'
import ModalDialog from './ModalDialog.vue'
import type { LibraryUpdated } from './library-types'
import type { State } from './types'
import './library.css'

const tabs = [
  { value:'account',label:'登录更新' }, { value:'file',label:'导入文件' }, { value:'edit',label:'修改养成' },
] as const
const sections = [
  { value:'cards',label:'成员与留影' }, { value:'instruments',label:'乐器（基建）' }, { value:'account',label:'角色评级与 TGW' },
] as const
type Tab = typeof tabs[number]['value']
const props = defineProps<{ open: boolean; tab: Tab; state: State; locked: boolean; issuePath: (path:string) => string }>()
const emit = defineEmits<{ close: []; 'update:tab': [tab: Tab]; changed: [] }>()
const section = ref<typeof sections[number]['value']>('cards')
const dialog = ref<InstanceType<typeof ModalDialog>>()
const editor = ref<InstanceType<typeof LibraryEditor>>()
const login = ref<InstanceType<typeof AccountLogin>>()
const file = ref<InstanceType<typeof LibraryUpdate>>()
const importing = ref(false)
const notice = ref('')
const pending = ref<Tab | 'close'>()
const continueButton = ref<HTMLButtonElement>()
const busy = computed(() => importing.value || editor.value?.saving || login.value?.busy)
const empty = computed(() => !props.state.account.counts.members && !props.state.account.counts.snaps)
const missing = computed(() => {
  const groups = new Map<string, number>()
  for (const item of props.state.account.validation.missing) {
    const name = props.issuePath(item.path)
    groups.set(name, (groups.get(name) ?? 0) + 1)
  }
  return [...groups]
})
const paging = computed(()=>editor.value?.batch ?? editor.value)
function top() { dialog.value?.scrollToTop() }
watch([() => props.tab,section],top,{flush:'post'})
watch(() => props.open,open => {
  if (!open) { pending.value = undefined; section.value = 'cards'; importing.value = false }
})
async function navigate(to: Tab | 'close') {
  if (busy.value || to === props.tab) return
  if (editor.value?.dirty) {
    pending.value = to
    await nextTick()
    continueButton.value?.focus()
  } else if (to === 'close') emit('close')
  else emit('update:tab',to)
}
function discard() {
  const action = pending.value
  pending.value = undefined
  editor.value?.discardDrafts()
  if (action) void navigate(action)
}
function updated(result: LibraryUpdated) {
  notice.value = result.message
  emit('changed')
}
</script>
<template>
  <ModalDialog ref="dialog" :open="open" title="我的卡库" layout="library" :busy="!!busy" @close="navigate('close')">
    <template #navigation>
      <LibraryTabs id="library" label="卡库管理" :selected="tab" :options="tabs" :disabled="!!busy" @select="navigate" />
      <LibraryTabs v-if="tab === 'edit'" id="growth" label="养成分类" class="library-subtabs"
        :selected="section" :options="sections" :disabled="!!busy" @select="section=$event" />
    </template>
    <p v-if="notice && tab === 'account'" class="small" role="status">{{ notice }}</p>
    <details v-if="!state.account.validation.ready && (!empty || state.account.validation.errors.length)" class="warning library-problems" aria-label="卡库问题">
      <summary>部分养成信息需要确认</summary>
      <ul>
        <li v-for="[name,count] in missing" :key="name">{{ name }} · {{ count }} 项待确认</li>
        <li v-for="(issue,index) in state.account.validation.errors" :key="index">{{ issuePath(issue.path) }} · {{ issue.message }}</li>
      </ul>
    </details>
    <section v-show="tab === 'account'" id="library-panel-account" role="tabpanel" aria-labelledby="library-tab-account">
      <AccountLogin v-if="tab === 'account'" ref="login" :empty="empty" :disabled="locked" :progress="state.accountSync"
        @updated="updated" @notice="notice=$event" />
    </section>
    <section v-show="tab === 'file'" id="library-panel-file" role="tabpanel" aria-labelledby="library-tab-file">
      <LibraryUpdate ref="file" :account="state.account" :watch-state="state.exportWatch" :disabled="locked"
        @busy="importing=$event" @changed="emit('changed')" />
    </section>
    <section v-show="tab === 'edit'" id="library-panel-edit" role="tabpanel" aria-labelledby="library-tab-edit">
      <LibraryEditor v-if="tab === 'edit'" ref="editor" :section="section" :revision="state.account.revision"
        :dataset-id="state.datasetId" :disabled="locked" :image-generation="state.imageGeneration"
        @changed="emit('changed')" @top="top" />
    </section>
    <template #footer>
      <template v-if="pending">
        <span role="status">放弃未保存的养成修改？</span>
        <button ref="continueButton" @click="pending=undefined">继续编辑</button>
        <button class="primary" @click="discard">放弃更改</button>
      </template>
      <template v-else>
        <div v-if="tab === 'edit' && editor?.journal" class="library-footer-group library-journal-actions">
          <button :disabled="editor.blocked || editor.dirty || !editor.journal.canUndo" @click="editor.commit('undo')">撤销</button>
          <button :disabled="editor.blocked || editor.dirty || !editor.journal.canRedo" @click="editor.commit('redo')">重做</button>
          <button :disabled="editor.blocked || editor.dirty || !editor.journal.modified" @click="editor.commit('restore')">恢复原始养成</button>
        </div>
        <div v-if="tab === 'edit' && section === 'cards' && editor?.journal && paging && paging.pageCount > 1" class="library-footer-group library-pagination" aria-label="卡牌分页">
          <button :disabled="editor.blocked || paging.page <= 0" @click="editor.turnPage(-1)">上一页</button>
          <span class="small">{{ paging.page + 1 }} / {{ paging.pageCount }}</span>
          <button :disabled="editor.blocked || paging.page+1 >= paging.pageCount" @click="editor.turnPage(1)">下一页</button>
        </div>
        <div class="library-footer-group library-footer-last">
          <template v-if="tab==='edit' && section==='cards' && editor">
            <button :disabled="editor.blocked || editor.dirty" @click="editor.toggleBatch()">{{editor.batchOpen?'已拥有':'添加与管理'}}</button>
            <button v-if="editor.batch?.selected.length" class="primary" :disabled="editor.blocked" @click="editor.batch.proceed()">{{editor.batch.verb}} {{editor.batch.selected.length}} 张</button>
          </template>
          <button v-if="tab === 'file' && state.account.canUndoFileUpdate"
            :disabled="locked || importing || !state.account.fileUpdateUndoable" @click="file?.undo()">撤销上次卡库更新</button>
          <button v-if="tab === 'account' && login?.available" type="submit" class="primary" form="library-login-form"
            :disabled="!login.canRead">{{ login.useSaved ? '更新账号数据' : '登录并读取卡库' }}</button>
          <template v-if="tab === 'edit' && editor && (section !== 'cards' || editor.dirty)">
            <span v-if="editor.dirty" class="small" role="status">{{ editor.edits.invalid ? '请更正输入' : `${editor.edits.changes.length} 项待保存` }}</span>
            <button class="primary" :disabled="editor.blocked || editor.edits.invalid || !editor.dirty" @click="editor.saveDrafts()">
              {{ editor.saving ? '正在保存…' : '保存更改' }}
            </button>
          </template>
          <button :disabled="!!busy" @click="navigate('close')">完成</button>
        </div>
      </template>
    </template>
  </ModalDialog>
</template>
