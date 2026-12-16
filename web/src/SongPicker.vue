<script setup lang="ts">
import { computed, ref } from 'vue'
import type { Song } from './types'
import { matches } from './song-search'
const props = defineProps<{ songs: Song[]; bands: { id: number; name: string }[]; musicId: number; disabled: boolean }>()
const emit = defineEmits<{ choose: [musicId: number, difficulty: string] }>()
const query = ref('')
const band = ref<number | ''>('')
const difficulty = ref('')
const names = computed(() => [...new Set(props.songs.flatMap(s => s.difficulties.map(d => d.name)))])
const filtered = computed(() => props.songs.filter(s => matches(s, query.value, band.value, difficulty.value)))
function choose(e: Event) { emit('choose', Number((e.target as HTMLSelectElement).value), difficulty.value) }
</script>
<template>
  <div class="song-picker">
    <label>搜索歌曲<input v-model="query" type="search" placeholder="日文、中文或罗马音" :disabled="disabled" aria-describedby="song-search-help"></label>
    <div class="form-grid">
      <label>乐队筛选<select v-model="band" :disabled="disabled"><option value="">全部乐队</option><option v-for="b in bands" :key="b.id" :value="b.id">{{ b.name }}</option></select></label>
      <label>难度筛选<select v-model="difficulty" :disabled="disabled"><option value="">全部难度</option><option v-for="d in names" :key="d">{{ d }}</option></select></label>
    </div>
    <label>歌曲搜索结果（{{ filtered.length }} 首）<select :value="musicId" :disabled="disabled || !filtered.length" :size="5" @change="choose"><option v-for="s in filtered" :key="s.id" :value="s.id">{{ s.name }} · {{ s.bandName }}</option></select></label>
    <p v-if="!filtered.length" role="status">没有符合条件的歌曲；当前选曲保持不变。</p>
  <p id="song-search-help" class="small">曲名优先显示游戏中文名，其次显示原曲名。也可用游戏里的英文名称搜索。</p>
  </div>
</template>
