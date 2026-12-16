<script setup lang="ts" generic="T extends string">
import { nextTick } from 'vue'
const props = defineProps<{
  id: string
  label: string
  selected: T
  options: readonly { value: T; label: string }[]
  disabled?: boolean
}>()
const emit = defineEmits<{ select: [tab: T] }>()

async function keyboard(event: KeyboardEvent, index: number) {
  const last = props.options.length - 1
  const target = { ArrowLeft: index === 0 ? last : index - 1,
    ArrowRight: index === last ? 0 : index + 1, Home: 0, End: last }[event.key]
  if (target == null || props.disabled) return
  event.preventDefault()
  const tab = props.options[target].value
  emit('select', tab)
  await nextTick()
  if (props.selected === tab) document.getElementById(`${props.id}-tab-${tab}`)?.focus()
}
</script>
<template>
  <div role="tablist" :aria-label="label" class="library-tabs">
    <button v-for="(option, index) in options" :id="`${id}-tab-${option.value}`" :key="option.value"
      type="button" role="tab" :aria-selected="selected === option.value"
      :aria-controls="`${id}-panel-${option.value}`" :tabindex="selected === option.value ? 0 : -1"
      :disabled="disabled" @click="emit('select',option.value)" @keydown="keyboard($event,index)">
      {{ option.label }}
    </button>
  </div>
</template>
