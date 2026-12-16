<script setup lang="ts">
import type { Theme } from './preferences'
defineProps<{ theme: Theme; disabled?: boolean }>()
defineEmits<{ toggle: [] }>()
</script>
<template>
  <button class="theme-toggle" :disabled="disabled" :aria-label="theme === 'dark' ? '切换为浅色主题' : '切换为深色主题'" :title="theme === 'dark' ? '切换为浅色主题' : '切换为深色主题'" @click="$emit('toggle')">
    <svg v-if="theme === 'light'" viewBox="0 0 24 24" aria-hidden="true"><path d="M21 12.8A9 9 0 0 1 11.2 3 9 9 0 1 0 21 12.8Z" /></svg>
    <svg v-else viewBox="0 0 24 24" aria-hidden="true"><circle cx="12" cy="12" r="4"/><path d="M12 2v2m0 16v2M2 12h2m16 0h2M4.93 4.93l1.42 1.42m11.3 11.3 1.42 1.42M4.93 19.07l1.42-1.42m11.3-11.3 1.42-1.42" /></svg>
  </button>
</template>
