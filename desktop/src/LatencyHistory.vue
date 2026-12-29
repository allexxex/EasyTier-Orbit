<script setup lang="ts">
import { computed } from 'vue'
import { formatLatency, sampleLimit, statuses, type HealthEvent } from './health'

const props = defineProps<{
  samples: (number | null)[]
  current: number | null
  events: HealthEvent[]
}>()
const valid = computed(() => props.samples.filter((ms): ms is number => ms != null))
const peak = computed(() => (valid.value.length ? Math.max(...valid.value) : null))
const points = computed(() => {
  const data = props.samples
  const step = 290 / Math.max(1, data.length - 1)
  const scale = 34 / Math.max(1, peak.value ?? 0)
  return data.flatMap((ms, i) =>
    ms == null
      ? []
      : [
          {
            x: 295 - (data.length - i - 1) * step,
            y: 39 - ms * scale,
            ms,
            start: data[i - 1] == null,
          },
        ],
  )
})
const line = computed(() =>
  points.value.map(({ x, y, start }) => (start ? 'M' : 'L') + x + ' ' + y).join(' '),
)
</script>

<template>
  <section class="trend" data-testid="health-history" aria-label="中继延迟与状态变化">
    <div class="metrics">
      <span
        >最新 <b data-testid="health-latest">{{ formatLatency(current) }}</b></span
      >
      <span
        >峰值 <b data-testid="health-peak">{{ formatLatency(peak) }}</b></span
      >
      <span
        >有效采样 <b data-testid="health-count">{{ valid.length }} 次</b></span
      >
    </div>
    <svg
      v-if="points.length"
      viewBox="0 0 300 44"
      preserveAspectRatio="none"
      role="img"
      :aria-label="'最近 ' + sampleLimit + ' 次观测的中继延迟，越靠右越新，缺少数据时断开'"
    >
      <path d="M5 39H295" stroke="var(--hair)" />
      <path
        :d="line"
        data-testid="health-trace"
        stroke="currentColor"
        stroke-linejoin="round"
        fill="none"
      />
      <circle
        v-for="({ x, y, ms }, i) of points"
        :key="i"
        :cx="x"
        :cy="y"
        :r="i === points.length - 1 && current != null ? 3.5 : 2"
        fill="currentColor"
      >
        <title>{{ formatLatency(ms) }}</title>
      </circle>
    </svg>
    <div class="caption">
      {{ points.length ? '最近 ' + samples.length + ' 次观测 · 右侧为最新' : '暂无有效中继延迟' }}
    </div>
    <ol aria-label="最近状态记录" data-testid="health-events">
      <li v-for="event in events.slice(0, 3)" :key="event.at">
        <time>{{ event.time }}</time
        >{{ statuses[event.state][0] }}
      </li>
    </ol>
  </section>
</template>

<style scoped>
.trend {
  background: var(--light);
  border-radius: 10px;
  margin: 0 0 10px;
  padding: 10px 12px;
  font-size: 12px;
  color: var(--muted);
  font-variant-numeric: tabular-nums;
}
.metrics {
  display: flex;
  flex-wrap: wrap;
  justify-content: space-between;
  gap: 4px 8px;
}
.metrics span {
  white-space: nowrap;
}
b {
  color: var(--text);
  font-weight: 600;
}
.trend svg {
  display: block;
  margin-top: 6px;
  width: 100%;
  height: 40px;
  color: var(--blue);
}
.caption {
  margin: 5px 0 0;
  font-size: 11px;
}
ol {
  border-top: 1px solid var(--hair);
  margin: 7px 0 0;
  padding: 6px 0 0;
  list-style: none;
}
li {
  line-height: 1.6;
  color: var(--text);
}
time {
  color: var(--muted);
  margin-right: 12px;
}
</style>
