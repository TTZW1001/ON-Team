<script setup lang="ts">
import { computed, useId } from 'vue'

const props = defineProps<{
  modelValue: number | string | null
  choices: readonly number[]
  label: string
  disabled?: boolean
  required?: boolean
}>()
const emit = defineEmits<{ 'update:modelValue': [value: number | string | null] }>()
const errorId = useId()
const number = computed(() => typeof props.modelValue === 'number' ? props.modelValue : null)
const empty = computed(() => props.modelValue == null || props.modelValue === '')
const available = computed(() => props.choices.length > 0)
const invalid = computed(() => !props.disabled && available.value &&
  (empty.value ? props.required : number.value == null || !props.choices.includes(number.value)))
const lower = computed(() => {
  const value = number.value
  if (value == null) return undefined
  for (let i = props.choices.length - 1; i >= 0; i--) if (props.choices[i] < value) return props.choices[i]
})
const higher = computed(() => number.value == null ? undefined : props.choices.find(n => n > number.value!))
function input(event: Event) {
  const raw = (event.target as HTMLInputElement).value
  const value = Number(raw)
  emit('update:modelValue', /^\d+$/.test(raw) && Number.isSafeInteger(value) ? value : raw)
}
function step(value?: number) {
  if (!props.disabled && value != null) emit('update:modelValue',value)
}
function keyboard(event: KeyboardEvent) {
  if (event.key !== 'ArrowDown' && event.key !== 'ArrowUp') return
  event.preventDefault()
  step(event.key === 'ArrowDown' ? lower.value : higher.value)
}
</script>
<template>
  <div class="growth-stepper">
    <div class="growth-stepper-control" :class="{'has-error':invalid}">
      <button type="button" :aria-label="`降低${label}`" :disabled="disabled || lower == null" @click="step(lower)">−</button>
      <input type="text" inputmode="numeric" autocomplete="off" role="spinbutton" :aria-label="label"
        :value="modelValue ?? ''" :placeholder="disabled ? '—' : '未知'" :disabled="disabled || !available"
        :aria-valuemin="choices[0]" :aria-valuemax="choices.at(-1)" :aria-valuenow="number ?? undefined"
        :aria-invalid="invalid || undefined" :aria-describedby="invalid ? errorId : undefined"
        @input="input" @keydown="keyboard">
      <button type="button" :aria-label="`提高${label}`" :disabled="disabled || higher == null" @click="step(higher)">＋</button>
    </div>
    <small v-if="invalid" :id="errorId" class="growth-input-error">
      {{ empty ? '请填写数值' : `请填写有效等级（${choices[0]}–${choices.at(-1)}）` }}
    </small>
  </div>
</template>
