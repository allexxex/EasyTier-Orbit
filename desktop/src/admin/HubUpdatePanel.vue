<script setup lang="ts">
import { RadioTower } from '@lucide/vue'
import type { Settings } from './types'
defineProps<{ status: NonNullable<Settings['hub_update']>; relays?: Settings['relay_update'] }>()
const labels: Record<string, string> = {
  enabled: '已开启', disabled: '已关闭', up_to_date: '已是最新版本', available: '发现新版本',
  updated: '更新成功', failed: '更新失败', checking: '检查中', updating: '更新中', configuring: '设置中',
}
</script>

<template>
  <section class="section-box">
    <h3><RadioTower />服务器更新</h3>
    <p>面板 {{ status.version }} · {{ status.enabled ? '自动更新开启' : '自动更新关闭' }} · {{ labels[status.result] || '等待检查' }}</p>
    <p v-if="status.available">发现新版本 {{ status.available }}</p>
    <p v-if="status.core_version">主控内核 {{ status.core_version }}<template v-if="status.core_available"> → {{ status.core_available }}</template></p>
    <p v-if="relays">
      中继 {{ relays.nodes.filter((n) => n.bound).length }} / {{ relays.nodes.length }} 台已接入
      · {{ relays.enabled ? '自动更新开启' : '自动更新关闭' }}<template v-if="relays.busy"> · 任务进行中</template>
    </p>
    <small>请由服务器所有者在 Web 面板的「全局设置」中管理面板更新和中继更新。</small>
  </section>
</template>
