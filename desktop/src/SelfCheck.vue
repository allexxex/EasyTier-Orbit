<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { invoke } from '@tauri-apps/api/core'
import { ListChecks, LoaderCircle } from '@lucide/vue'
import { demo, message, origin } from './api'
import type { Server } from './servers'
type Report = {
  core: 'ready' | 'invalid' | 'missing' | 'unknown'
  elevated: boolean | null
  expected: number
  matched: number | null
  overlap: boolean | null
  endpoint: string
}
const props = defineProps<{ selected: Server; servers: Server[] }>()
const target = computed(() => props.selected.device || props.selected.address.trim())
const addresses = computed(() =>
  props.servers.flatMap((s) =>
    s.active && !s.stale
      ? (s.data?.rooms
          .filter((r) => (r.enabled || r.legacy_paused) && r.room_enabled)
          .map(({ virtual_ip, instance_id }) => ({ virtual_ip, instance_id })) ?? [])
      : [],
  ),
)
const current = computed(() => JSON.stringify([target.value, addresses.value]))
const result = ref<Report>()
const busy = ref(false)
const failure = ref('')
let ticket = 0
watch(current, () => {
  ticket++
  result.value = undefined
  failure.value = ''
  busy.value = false
})
const rows = computed(() => {
  const r = result.value
  if (!r) return []
  return [
    [
      '内核文件',
      {
        ready: '已通过校验',
        missing: '请先导入内核',
        invalid: '文件校验失败',
        unknown: '无法读取',
      }[r.core],
    ],
    [
      '进程权限',
      r.elevated == null ? '无法读取' : r.elevated ? '管理员' : '普通用户，建网卡可能需要提权',
    ],
    [
      '网卡地址',
      !r.expected
        ? '暂无已启用的房间'
        : r.matched == null
          ? '无法核实本机网卡和路由'
          : '匹配 ' + r.matched + ' / ' + r.expected + ' 个房间地址',
    ],
    [
      '网段和路由',
      !r.expected
        ? '暂无房间可比对'
        : r.overlap == null
          ? '无法判断'
          : r.overlap
            ? '发现冲突，请查看房间列表中的提示'
            : '未发现重叠',
    ],
    [
      '接入服务',
      r.endpoint === 'skipped'
        ? '未填写设备接入地址'
        : r.endpoint === 'ready'
          ? '可访问'
          : message(r.endpoint),
    ],
  ]
})
async function check() {
  if (busy.value) return
  const id = ++ticket
  busy.value = true
  result.value = undefined
  failure.value = ''
  try {
    let base: string | null = null
    let invalid = ''
    if (target.value)
      try {
        base = origin(target.value)
      } catch {
        invalid = 'invalid_server'
      }
    if (demo) {
      failure.value = '演示模式不读取系统信息或访问服务器。'
      return
    }
    const value = await invoke<Report>('network_check', { base, rooms: addresses.value })
    if (id === ticket) result.value = { ...value, endpoint: invalid || value.endpoint }
  } catch {
    if (id === ticket) failure.value = '自检未完成，请重试。'
  } finally {
    if (id === ticket) busy.value = false
  }
}
</script>
<template>
  <div class="inspection">
    <button class="outline" data-testid="self-check" :disabled="busy" @click="check">
      <LoaderCircle v-if="busy" class="spin" /><ListChecks v-else />{{
        busy ? '检查中…' : '一键自检'
      }}
    </button>
    <small>{{
      failure || '在本机核对各房间的虚拟网卡、地址和路由。仅访问当前服务器的健康接口。'
    }}</small>
    <div v-if="rows.length" data-testid="self-check-result" aria-live="polite">
      <div v-for="[name, value] in rows" :key="name">
        <span>{{ name }}</span
        ><b>{{ value }}</b>
      </div>
    </div>
  </div>
</template>
<style scoped>
.inspection {
  margin: 10px 0 14px;
  padding: 10px 12px;
  border-radius: 10px;
  background: var(--light);
  display: flex;
  gap: 10px;
  align-items: center;
}
.inspection:has([aria-live]) {
  display: block;
}
.inspection:has([aria-live]) small {
  display: block;
  margin-top: 6px;
}
.inspection button {
  min-height: 32px;
  padding: 0 9px;
  font-size: 12px;
  flex-shrink: 0;
  background: white;
}
.inspection svg {
  width: 15px;
}
.inspection small {
  font-size: 11px;
  line-height: 1.6;
}
[aria-live] > div {
  display: flex;
  justify-content: space-between;
  font-size: 12px;
  gap: 12px;
  margin-top: 7px;
}
span {
  color: var(--muted);
  flex: none;
}
b {
  text-align: right;
  font-weight: 500;
  overflow-wrap: anywhere;
}
</style>
