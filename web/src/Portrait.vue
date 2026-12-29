<script setup lang="ts">
import { computed } from 'vue'
const props = defineProps<{ id?: string }>()
const colors = [
  ['#93d2ff', '#352342', '#ad6170', '#ffcca4', '#4372d2'],
  ['#f2ba7d', '#562c39', '#fb7947', '#ffd9a8', '#257580'],
  ['#80d9c9', '#123544', '#2c6073', '#ffc594', '#eb7261'],
  ['#c1a2ed', '#462e69', '#8658b6', '#ffcb9f', '#7558bd'],
  ['#ffc4bd', '#913650', '#e76387', '#ffe1c3', '#df576d'],
  ['#8fdabd', '#392838', '#95502b', '#f3a875', '#437371'],
  ['#f2c871', '#25293e', '#575779', '#ffc99f', '#5460aa'],
  ['#89b9e7', '#434969', '#dde9ff', '#f1b493', '#425576'],
]
const index = computed(() => [...(props.id || '')].reduce((a, c) => (a * 31 + c.charCodeAt(0)) % 8, 0))
const c = computed(() => colors[index.value])
</script>
<template>
  <svg viewBox="0 0 18 18" class="portrait" shape-rendering="crispEdges" aria-hidden="true">
    <rect :fill="c[0]" width="18" height="18" />
    <path :fill="c[1]" d="M2 18v-2h2v-1h2v-1H4v-2H3V8H2V6h1V4h2V3h2V2h6v1h2v2h1v7h-2v2h-2v1h2v1h2v2" />
    <path :fill="c[3]" d="M6 7h8v5h-1v1h-2v2H8v-2H6v-2H4V9h2Z" />
    <path :fill="c[2]" d="M4 5h2V4h2V3h4v1h2v2h1v2h-3V6h-1v1H9v1H6v1H4Z" />
    <path :fill="c[1]" d="M8 9h1v2H8Zm4 0h1v2h-1ZM7 7h2v1H7Z" />
    <path fill="#be704d" d="M10 12h2v1h-2z" />
    <path :fill="c[4]" d="M4 18v-2h3v-1h1v1h3v-1h1v1h2v2" />
    <path v-if="index % 3 === 1" fill="#faf2d4" d="M3 5h12v1H3zm2-1h4v1H5Z" />
    <path v-if="index % 3 === 2" fill="#211f30" d="M6 9h9v2H7Zm-3-1h2v4H3Z" />
    <path v-if="index % 3 === 2" fill="white" d="M7 9h1v1H7zm5 0h1v1h-1Z" />
    <path v-if="index % 3 === 0" fill="#fff5bb" d="M5 6h1V5h1v1h1v1H7v1H6V7H5Z" />
  </svg>
</template>
