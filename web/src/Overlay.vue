<script setup lang="ts">
import { ref, onMounted, onBeforeUnmount } from 'vue'
import { ui } from './store'
const props = defineProps<{ title: string; side?: boolean; inactive?: boolean }>()
const emit = defineEmits<{ dismiss: [] }>()
const panel = ref<HTMLElement>()
const last = document.activeElement
function elements() {
  return [
    ...panel.value!.querySelectorAll<HTMLElement>(
      'input:not(:disabled),button:not(:disabled),select:not(:disabled),[tabindex="0"]'
    ),
  ].filter((e) => e.offsetWidth)
}
function trap(e: KeyboardEvent) {
  if (e.key !== 'Tab' || props.inactive) return
  const list = elements()
  const i = list.findIndex((el) => el === document.activeElement)
  if (i < 0 || (!e.shiftKey && i === list.length - 1) || (e.shiftKey && i === 0)) {
    e.preventDefault()
    list[e.shiftKey ? list.length - 1 : 0]?.focus()
  }
}
onMounted(() => {
  ;(panel.value?.querySelector<HTMLElement>('[data-focus]') || panel.value)?.focus()
})
onBeforeUnmount(() => {
  if (last instanceof HTMLElement) last.focus({ preventScroll: true })
})
</script>
<template>
  <div
    class="shade"
    :class="{ side }"
    :inert="inactive"
    @click.self="!ui.busy && emit('dismiss')"
    @keydown="trap"
  >
    <section ref="panel" class="dialog" role="dialog" tabindex="-1" aria-modal="true" :aria-label="title">
      <slot />
    </section>
  </div>
</template>
