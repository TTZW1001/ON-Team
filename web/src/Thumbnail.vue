<script setup lang="ts">
import { onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { thumbnailRequest } from './thumbnail-requests'
const props = defineProps<{ src?: string | null; alt: string; generation: number }>()
const target = ref<HTMLElement>()
const objectUrl = ref('')
const failed = ref(false)
const loading = ref(false)
let observer: IntersectionObserver | undefined
let controller: AbortController | undefined
let timeout: ReturnType<typeof setTimeout> | undefined
let serial = 0
function reset() {
  serial++; controller?.abort(); clearTimeout(timeout); observer?.disconnect()
  if (objectUrl.value) URL.revokeObjectURL(objectUrl.value)
  objectUrl.value = ''; failed.value = false; loading.value = false
}
async function load(version: number, attempt = 0) {
  if (version !== serial) return
  if (!props.src) { failed.value = true; return }
  loading.value = true; controller = new AbortController()
  try {
    const response = await thumbnailRequest(props.src,controller.signal)
    if (version !== serial) return
    if ((response.status === 202 || response.status >= 500) && attempt < 59) {
      timeout = setTimeout(() => load(version, attempt + 1), Math.min(5000, Math.max(2000, response.retryAfterMs ?? 2000)))
      return
    }
    if (response.status !== 200 || !response.blob) { failed.value = true; loading.value = false; return }
    objectUrl.value = URL.createObjectURL(response.blob); loading.value = false
  } catch {
    if (version === serial) {
      if (attempt < 3) timeout = setTimeout(() => load(version,attempt+1),1500)
      else { failed.value = true; loading.value = false }
    }
  }
}
function observe() {
  reset()
  observer = new IntersectionObserver(entries => {
    if (entries.some(e => e.isIntersecting)) { observer?.disconnect(); void load(serial) }
  }, { rootMargin: '80px' })
  if (target.value) observer.observe(target.value)
}
onMounted(observe)
watch(() => [props.src, props.generation], observe, { flush: 'post' })
onBeforeUnmount(reset)
</script>
<template>
  <span ref="target" class="thumbnail" :aria-busy="loading">
    <img v-if="objectUrl && !failed" :src="objectUrl" :alt="alt" width="128" height="128" decoding="async" @error="failed = true; loading = false">
    <span v-else role="img" :aria-label="alt + (failed ? '，图片暂不可用' : loading ? '，图片加载中' : '，图片按需加载')" class="thumbnail-fallback">{{ failed ? '暂无图片' : loading ? '加载图片…' : '图片按需加载' }}</span>
  </span>
</template>
