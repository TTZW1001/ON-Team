<script setup lang="ts">
import { computed, nextTick, onMounted, ref, watch } from 'vue'
import { api } from './api'
import BatchCards from './BatchCards.vue'
import GrowthStepper from './GrowthStepper.vue'
import ModalDialog from './ModalDialog.vue'
import Thumbnail from './Thumbnail.vue'
import type { Growth, Instrument, Library, LibraryCard } from './types'

const props = defineProps<{
  revision: string
  datasetId: string
  disabled: boolean
  imageGeneration: number
  section: 'cards' | 'instruments' | 'account'
}>()
const emit = defineEmits<{ changed: []; top: [] }>()
type Field = 'level' | 'rank' | 'awake' | 'liveSkillLevel' | 'gekisouSkillLevel'
type NumberDraft = number | string | null
type ItemDraft = { owned: boolean | null; level: NumberDraft }
type Change = { kind: string; id: number; fields: Record<string, number | boolean | null> }
const memberFields: Field[] = ['level', 'rank', 'awake', 'liveSkillLevel', 'gekisouSkillLevel']
const labels: Record<Field, string> = {
  level: '等级', rank: '觉醒星数', awake: '特训阶段', liveSkillLevel: '普通技能等级', gekisouSkillLevel: '激奏技能等级',
}
const operations: Record<string, string> = {
  batch:'批量管理',archive:'导入档案',fileUpdate: '卡库更新', edit: '修改养成', undo: '撤销', redo: '重做', restore: '恢复原始养成', importRepair: '恢复导入乐器',
}
const library = ref<Library>()
const loading = ref(false)
const saving = ref(false)
const batchOpen = ref(false)
const batch = ref<InstanceType<typeof BatchCards>>()
function toggleBatch(){batchOpen.value=!batchOpen.value; emit('top')}
watch(library,(v,old)=>{if(v&&!old&&!v.cards.members.length&&!v.cards.snaps.length)batchOpen.value=true})
const notice = ref('')
const error = ref('')
const journal = computed(() => library.value?.cultivation)
const blocked = computed(() => props.disabled || saving.value || loading.value)
const itemDrafts = ref<Record<number, ItemDraft>>({})
const rankDrafts = ref<Record<number, NumberDraft>>({})
const tgwDraft = ref<NumberDraft>(null)
const kind = ref<'members' | 'snaps'>('members')
const query = ref('')
const page = ref(0)
const selected = ref<LibraryCard>()
const cardDraft = ref<Partial<Record<Field, NumberDraft>>>({})
const cardClosePrompt = ref(false)
const keepCardButton = ref<HTMLButtonElement>()
const cardError = ref('')
let previousCardScroll: { container: Element; top: number } | undefined
const rows = computed(() => {
  const needle = query.value.trim().toLowerCase()
  return library.value?.cards[kind.value].filter(({ card }) =>
    [card.name, card.character, String(card.id)].some(text => text.toLowerCase().includes(needle))) ?? []
})
const pageSize = 12
const pageCount = computed(() => Math.max(1, Math.ceil(rows.value.length / pageSize)))
const visible = computed(() => rows.value.slice(page.value * pageSize, (page.value + 1) * pageSize))
const fields = computed<Field[]>(() => kind.value === 'members' ? memberFields : ['level', 'rank'])
const cap = computed(() => selected.value?.rules?.caps[String(cardDraft.value[kind.value === 'members' ? 'awake' : 'rank'])])
const snapSkills = computed(() => selected.value?.rules?.derivedSkills?.[String(cardDraft.value.rank)])
const account = computed(() => library.value?.accountGrowth)
const showNumber = (value: number | null | undefined) => value ?? '未知'
const sameNumber = (draft: NumberDraft, original: number | null | undefined) =>
  draft === (original ?? null) || (draft === '' && original == null)
const valid = (value: NumberDraft | undefined, options: readonly number[]): value is number =>
  typeof value === 'number' && options.includes(value)

function byBand<T extends { bandId: number | null }>(entries: T[]) {
  const bands = library.value?.bands ?? []
  const grouped = bands.map(b => ({ ...b, entries: entries.filter(row => row.bandId === b.id) }))
    .filter(b => b.entries.length > 0)
  const other = entries.filter(row => !bands.some(b => b.id === row.bandId))
  if (other.length) grouped.push({ id: -1, name: '其他', entries: other })
  return grouped
}
const instrumentGroups = computed(() => byBand(library.value?.instruments ?? []))
const characterGroups = computed(() => byBand(account.value?.characters ?? []))
function itemValue(item: Instrument): ItemDraft { return itemDrafts.value[item.id] ?? item.growth }
function itemBonus(item: Instrument) {
  const {owned,level} = itemValue(item)
  const bonus = owned && valid(level,item.levels) ? item.bonuses[level] : null
  return bonus ? `${bonus.stat} +${bonus.basisPoints / 100}%` : null
}
function changeOwnership(item: Instrument, event: Event) {
  const value = (event.target as HTMLSelectElement).value
  const owned = value === 'owned' ? true : value === 'unowned' ? false : null
  itemDrafts.value[item.id] = { owned, level:itemValue(item).level }
}
const rankValue = (row: NonNullable<typeof account.value>['characters'][number]) =>
  row.id in rankDrafts.value ? rankDrafts.value[row.id] : row.value
const rankTotal = computed(() => {
  if (!account.value) return null
  const values = account.value.characters.map(rankValue)
  if (values.every(value => valid(value, account.value!.rankOptions))) return values.reduce((a,b) => a+b,0)
  if (!account.value.characters.some(row => !sameNumber(rankValue(row),row.value))) return account.value.totalRank
  return null
})
function bonusAt(table: [number,number][], value: NumberDraft) {
  if (typeof value !== 'number') return null
  for (let i = table.length - 1; i >= 0; i--) if (table[i][0] <= value) return table[i][1]
  return 0
}
const totalBonus = computed(() => account.value ? bonusAt(account.value.totalBonuses, rankTotal.value) : null)
const tgwBonus = computed(() => account.value && valid(tgwDraft.value, account.value.tgw.levels)
  ? (account.value.tgw.powerBonusBp[tgwDraft.value] ?? 0) / 100 : null)
const edits = computed(() => {
  let invalid = false
  const changes: Change[] = []
  const growth = account.value
  if (!library.value || !growth) return { changes, invalid }
  for (const item of library.value.instruments) {
    const draft = itemDrafts.value[item.id]
    if (!draft || (draft.owned === item.growth.owned &&
        (draft.owned !== true || sameNumber(draft.level,item.growth.level)))) continue
    if (draft.owned && !valid(draft.level,item.levels)) invalid = true
    else changes.push({ kind:'bandItems', id:item.id, fields:{ owned:draft.owned, level:draft.owned ? Number(draft.level) : null } })
  }
  for (const row of growth.characters) {
    const draft = rankValue(row)
    if (sameNumber(draft,row.value)) continue
    if (valid(draft,growth.rankOptions)) changes.push({ kind:'characterRanks', id:row.id, fields:{ value:draft } })
    else invalid = true
  }
  if (!sameNumber(tgwDraft.value,growth.tgw.value)) {
    if (valid(tgwDraft.value,growth.tgw.levels)) changes.push({ kind:'tgw', id:0, fields:{ value:tgwDraft.value } })
    else invalid = true
  }
  return { changes, invalid }
})
const dirty = computed(() => edits.value.invalid || edits.value.changes.length > 0)
function discardDrafts() {
  itemDrafts.value = {}
  rankDrafts.value = {}
  tgwDraft.value = account.value?.tgw.value ?? null
}

function choices(field: Field) {
  const rules = selected.value?.rules
  if (!rules) return []
  if (field === 'level') return cap.value == null ? [] : rules.levels.filter(n => n <= cap.value!)
  if (field === 'rank') return rules.ranks
  return rules[field] ?? []
}
const changedFields = computed(() => fields.value.filter(f =>
  selected.value && !sameNumber(cardDraft.value[f] ?? null,selected.value.growth[f])))
const cardInvalid = computed(() => changedFields.value.length > 0 &&
  (!valid(cardDraft.value.level,choices('level')) || changedFields.value.some(f => !valid(cardDraft.value[f],choices(f)))))
function openCard(row: LibraryCard, event: MouseEvent) {
  const container = (event.currentTarget as HTMLElement).closest('.modal-content')
  previousCardScroll = container ? { container, top:container.scrollTop } : undefined
  selected.value = row
  cardDraft.value = Object.fromEntries(fields.value.map(f => [f,row.growth[f] ?? null]))
  cardClosePrompt.value = false
  cardError.value = ''
}
function closeCard() {
  selected.value = undefined
  cardClosePrompt.value = false
  const scroll = previousCardScroll
  previousCardScroll = undefined
  if (scroll) void nextTick(() => { scroll.container.scrollTop = scroll.top })
}
async function requestCardClose() {
  if (cardClosePrompt.value) { cardClosePrompt.value = false; return }
  if (!changedFields.value.length) { closeCard(); return }
  cardClosePrompt.value = true
  await nextTick()
  keepCardButton.value?.focus()
}
function summary(growth: Growth, detailed = false) {
  const shared = `等级 ${showNumber(growth.level)} · ${kind.value === 'members' ? '觉醒' : '突破'} ${showNumber(growth.rank)}`
  if (kind.value === 'snaps') return shared
  const normal = `${shared} · 特训 ${showNumber(growth.awake)} · 普通技能 ${showNumber(growth.liveSkillLevel)}`
  return detailed ? `${normal} · 激奏技能 ${showNumber(growth.gekisouSkillLevel)}` : normal
}
function skillsText(skills: { level: number }[] | undefined) {
  return skills?.length ? skills.map(skill => skill.level).join(' / ') : '无'
}

let loadVersion = 0
async function load(keepDrafts = false) {
  const version = ++loadVersion
  loading.value = true
  try {
    const next = await api<Library>('library')
    if (version === loadVersion) {
      library.value = next
      if (!keepDrafts) discardDrafts()
    }
  } catch (e) {
    if (version === loadVersion) error.value = (e as Error).message
  } finally {
    if (version === loadVersion) loading.value = false
  }
}
async function commit(operation: string, changes?: Change[]) {
  if (!library.value || blocked.value) return
  const body = { operation, baseRevision:library.value.revision,
    ...(changes ? { format:'ournotes-team-up.cultivation-overrides/1',changes } : {}) }
  saving.value = true
  error.value = ''; cardError.value = ''; notice.value = ''
  try {
    await api('cultivation',body)
    await load(!!selected.value)
    closeCard()
    emit('changed')
    notice.value = `${operations[operation]}已保存。下次配队将使用最新养成。`
  } catch (e) {
    if (selected.value) cardError.value = (e as Error).message
    else error.value = (e as Error).message
  } finally { saving.value = false }
}
function saveDrafts() {
  if (dirty.value && !edits.value.invalid) return commit('edit',edits.value.changes)
}
function saveCard() {
  if (!selected.value || cardInvalid.value || !changedFields.value.length) return
  const fields = Object.fromEntries(changedFields.value.map(f => [f,Number(cardDraft.value[f])]))
  return commit('edit',[{kind:kind.value,id:selected.value.card.id,fields}])
}
function turnPage(offset: number) {
  if(batch.value)batch.value.page+=offset
  else page.value+=offset
  emit('top')
}
watch([kind,query],() => { page.value = 0 })
watch(pageCount,count => { page.value = Math.min(page.value,count-1) })
watch(() => [props.revision,props.datasetId],async ([revision,dataset], [,oldDataset]) => {
  if (revision === library.value?.revision && dataset === oldDataset) return
  const hadDrafts = dirty.value || changedFields.value.length > 0
  closeCard()
  await load()
  if (hadDrafts) notice.value = '卡库或资料已更新，已重新载入养成。请重新核对未保存的修改。'
})
onMounted(load)
defineExpose({ batchOpen,batch,toggleBatch,blocked, saving, dirty, journal, edits, page, pageCount, turnPage, commit, saveDrafts, discardDrafts })
</script>
<template>
  <div class="library-editor">
    <p v-if="error" class="error" role="alert">{{ error }}</p>
    <p v-if="notice" class="small library-editor-notice" role="status">{{ notice }}</p>
    <p v-if="!library && !error" role="status">正在读取已拥有卡牌…</p>
    <template v-if="library">
      <section v-show="section === 'cards'" id="growth-panel-cards" role="tabpanel" aria-labelledby="growth-tab-cards">
        <div v-if="!batchOpen" class="library-filters">
          <label>卡牌种类<select v-model="kind" :disabled="blocked"><option value="members">成员卡</option><option value="snaps">留影</option></select></label>
          <label>查找已拥有卡牌<input v-model="query" type="search" placeholder="名称、角色或 ID" :disabled="blocked"></label>
          <span class="small">{{ rows.length }} 张</span>
        </div>
        <BatchCards v-if="batchOpen" ref="batch" :image-generation="imageGeneration" :page-size="pageSize" :revision="revision" :disabled="blocked" @changed="notice='';emit('changed')" @busy="saving=$event"/>
        <div v-else class="library-card-list">
          <article v-for="row in visible" :key="kind+row.card.id" class="library-owned">
            <Thumbnail :src="row.card.thumbnail" :alt="row.card.name" :generation="imageGeneration" />
            <div class="library-card-info">
              <span v-if="row.card.character" class="small">{{ row.card.character }}</span>
              <strong :title="row.card.name">{{ row.card.name }}</strong>
              <span class="small">{{ summary(row.growth) }}</span>
              <span v-if="row.excluded" class="small">{{ row.excluded }}</span>
            </div>
            <button :disabled="blocked || !row.rules" @click="openCard(row,$event)" :aria-label="`编辑${kind === 'members' ? '成员卡' : '留影'} #${row.card.id}`">编辑养成</button>
          </article>
        </div>
        <p v-if="!batchOpen && !visible.length" role="status">没有符合条件的已拥有卡牌。</p>
      </section>
      <section v-show="section === 'instruments'" id="growth-panel-instruments" role="tabpanel" aria-labelledby="growth-tab-instruments">
        <p class="small library-panel-hint">按实际拥有状态和等级填写。加成仅适用于乐器指定的成员。</p>
        <section v-for="group in instrumentGroups" :key="group.id" class="library-band">
          <h3>{{ group.name }}</h3>
          <ul class="library-growth-list">
            <li v-for="item in group.entries" :key="item.id" class="library-growth-row">
              <div><strong>{{ item.name }}</strong><small v-if="itemBonus(item)" class="small">{{ itemBonus(item) }}</small></div>
              <select :aria-label="`${item.name}拥有状态`" :disabled="blocked"
                :value="itemValue(item).owned === true ? 'owned' : itemValue(item).owned === false ? 'unowned' : 'unknown'"
                @change="changeOwnership(item,$event)">
                <option value="unknown">未知</option><option value="owned">已拥有</option><option value="unowned">未拥有</option>
              </select>
              <GrowthStepper :label="`${item.name}等级`" :model-value="itemValue(item).owned === true ? itemValue(item).level : null" :choices="item.levels"
                :disabled="blocked || itemValue(item).owned !== true" :required="item.id in itemDrafts"
                @update:model-value="itemDrafts[item.id]={owned:true,level:$event}" />
            </li>
          </ul>
        </section>
      </section>
      <section v-show="section === 'account'" id="growth-panel-account" role="tabpanel" aria-labelledby="growth-tab-account">
        <template v-if="account">
          <div class="library-account-overview">
            <section class="library-growth-summary" aria-label="角色总评级">
              <h3>角色总评级</h3>
              <strong>{{ rankTotal ?? '待补齐' }}</strong>
              <small v-if="totalBonus != null">全员各项属性基础值 +{{ totalBonus }}</small>
            </section>
            <section class="library-growth-summary" aria-label="TGW 等级">
              <h3>TGW 等级</h3>
              <GrowthStepper v-model="tgwDraft" label="TGW 等级" :choices="account.tgw.levels" :disabled="blocked"
                :required="!sameNumber(tgwDraft,account.tgw.value)" />
              <small v-if="tgwBonus != null">综合力加成 +{{ tgwBonus }}%</small>
            </section>
          </div>
          <section v-for="group in characterGroups" :key="group.id" class="library-band">
            <h3>{{ group.name }}</h3>
            <ul class="library-growth-list">
              <li v-for="row in group.entries" :key="row.id" class="library-growth-row library-rank-row">
                <div><strong>{{ row.name }}</strong>
                  <small v-if="valid(rankValue(row),account.rankOptions)" class="small">各项属性 +{{ bonusAt(account.rankBonuses,rankValue(row)) }}</small>
                </div>
                <GrowthStepper :label="`${row.name}角色评级`" :model-value="rankValue(row)" :choices="account.rankOptions"
                  :disabled="blocked" :required="!sameNumber(rankValue(row),row.value)"
                  @update:model-value="rankDrafts[row.id]=$event" />
              </li>
            </ul>
          </section>
        </template>
      </section>
      <details class="library-history">
        <summary>最近修订记录（{{ library.cultivation.history.length }}）</summary>
        <ol><li v-for="h in [...library.cultivation.history].reverse()" :key="h.id">
          {{ operations[h.operation] }} · {{ h.at }}
          <ul><li v-for="change in h.changes" :key="change.kind+change.id">
            {{ ({members:'成员卡',snaps:'留影',bandItems:'乐器',characterRanks:'角色评级',tgw:'TGW'}[change.kind] || change.kind) }}{{ change.kind==='tgw'?'':' #'+change.id }}
            {{ Object.entries(change.fields).map(([f,v]) => `${change.kind === 'snaps' && f === 'rank' ? '留影突破阶段' : f === 'owned' ? '拥有状态' : f === 'value' ? (change.kind === 'tgw' ? '等级' : '评级') : labels[f as Field] || f} ${v.before === true ? '已拥有' : v.before === false ? '未拥有' : showNumber(v.before)} → ${v.after === true ? '已拥有' : v.after === false ? '未拥有' : showNumber(v.after)}`).join('，') }}
          </li></ul>
        </li></ol>
      </details>
    </template>
    <ModalDialog :open="!!selected" title="编辑卡牌养成" layout="card-edit" :busy="saving" @close="requestCardClose">
      <template v-if="selected">
        <div class="library-card-heading">
          <Thumbnail :src="selected.card.thumbnail" :alt="selected.card.name" :generation="imageGeneration" />
          <div><span class="small">{{ selected.card.character || '留影' }} · #{{ selected.card.id }}</span><h3>{{ selected.card.name }}</h3>
            <p class="small">当前养成 · {{ summary(selected.growth,true) }}</p>
          </div>
        </div>
        <div class="library-card-fields">
          <div v-for="field in fields" :key="field">
            <div class="library-field-label">{{ kind === 'snaps' && field === 'rank' ? '留影突破阶段' : labels[field] }}</div>
            <GrowthStepper :model-value="cardDraft[field] ?? null" :choices="choices(field)" :disabled="blocked"
              :required="field === 'level' && changedFields.length > 0"
              :label="kind === 'snaps' && field === 'rank' ? '留影突破阶段' : labels[field]" @update:model-value="cardDraft[field]=$event" />
          </div>
        </div>
        <p class="small">等级上限 {{ cap ?? '待确认阶段' }}<template v-if="snapSkills"> · 普通技能等级 {{ skillsText(snapSkills.normal) }} · 激奏技能等级 {{ skillsText(snapSkills.gekisou) }}</template></p>
        <p v-if="selected.excluded" class="small">{{ selected.excluded }}</p>
        <p v-if="cardError" class="error" role="alert">{{ cardError }}</p>
      </template>
      <template #footer>
        <template v-if="cardClosePrompt">
          <span role="status">放弃未保存的卡牌修改？</span>
          <button ref="keepCardButton" @click="cardClosePrompt=false">继续编辑</button>
          <button class="primary" @click="closeCard">放弃更改</button>
        </template>
        <template v-else>
          <button :disabled="saving" @click="requestCardClose">取消</button>
          <button class="primary" :disabled="blocked || cardInvalid || !changedFields.length" @click="saveCard">
            {{ saving ? '正在保存…' : '保存养成' }}
          </button>
        </template>
      </template>
    </ModalDialog>
  </div>
</template>
