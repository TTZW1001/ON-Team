<script setup lang="ts">
import { computed, ref } from 'vue'
import type { Song } from './types'
import { matches } from './song-search'

type Row = { song:Song; chart:Song['difficulties'][number]; action?:'include'|'exclude'; selected:boolean }
const props = defineProps<{ rows:Row[]; difficulty?:string; disabled:boolean }>()
const emit = defineEmits<{ change:[id:number,action:string] }>()
const query = ref('')
const onlyExceptions = ref(false)
const open = ref(false)
const excluded = computed(()=>props.rows.filter(r=>r.action==='exclude').length)
const included = computed(()=>props.rows.filter(r=>r.action==='include').length)
const visible = computed(()=>props.rows.filter(r=>(!onlyExceptions.value || r.action) &&
  (!query.value.trim() || matches(r.song,query.value,'',''))))
</script>

<template>
  <details @toggle="open=($event.target as HTMLDetailsElement).open">
    <summary>歌曲例外 · {{difficulty}} · 排除 {{excluded}} 首 · 保留 {{included}} 首</summary>
    <div v-if="open" class="exceptions">
      <p class="small">排除打不过的歌，或保留超出等级范围的歌。仅对当前难度生效，乐队筛选仍然有效。</p>
      <div class="tools">
        <input v-model="query" type="search" aria-label="搜索歌曲例外" placeholder="搜索歌名或歌曲编号">
        <label class="check"><input v-model="onlyExceptions" type="checkbox">只看例外</label>
      </div>
      <div class="songs">
        <label v-for="{song,chart,action,selected} in visible" :key="chart.scoreId" class="entry">
          <span>{{song.name}}<small>Lv.{{chart.level}} · {{song.bandName}} · {{selected?'参与比较':'不参与'}}</small></span>
          <select :value="action ?? ''" :disabled="disabled" :aria-label="song.name+' '+difficulty+' 比较方式'"
                  @change="emit('change',chart.scoreId,($event.target as HTMLSelectElement).value)">
            <option value="">按等级</option><option value="exclude">排除</option><option value="include">保留</option>
          </select>
        </label>
        <p v-if="!visible.length" class="small">当前筛选下没有匹配的歌曲。</p>
      </div>
    </div>
  </details>
</template>

<style scoped>
summary { padding:10px 0; cursor:pointer }
.exceptions p { margin:0 }
.exceptions { display:grid; gap:10px; padding:10px 0 }
.tools,.entry { display:grid; grid-template-columns:minmax(0,1fr) 8rem; gap:12px; align-items:center }
.tools .check { margin:0; white-space:nowrap }
.songs { max-height:min(32vh,300px); overflow-y:auto; overscroll-behavior:contain }
.entry { margin:0; padding:7px 4px; border-bottom:1px solid var(--border); overflow-wrap:anywhere }
.entry small { display:block; margin-top:3px; color:var(--muted) }
.entry select { margin:0; padding:6px 10px }
</style>
