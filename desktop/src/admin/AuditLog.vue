<script setup lang="ts">
import { computed, ref } from 'vue'
import { Search } from '@lucide/vue'
import type { AdminDevice, AdminRoom, Audit } from './types'

const props = defineProps<{ audit: Audit[]; rooms?: AdminRoom[]; devices?: AdminDevice[] }>()
const search = ref('')
const actions: Record<string, string> = {
  'room.create': '创建房间',
  'room.update': '更新房间',
  'room.password': '更新加入方式或密码',
  'room.delete': '删除房间',
  'room.expired': '房间到期',
  'device.register': '设备报到',
  'device.update': '更新设备',
  'member.join': '加入房间',
  'member.remove': '移除成员',
  'member.toggle': '切换房间连接',
  'member.assign.member': '分配成员',
  'member.assign.owner': '指定房主',
  'member.assign.observer': '分配观察者',
  'settings.update': '更新服务器设置',
  'credential.issued': '签发凭证',
  'credential.revoked': '撤销凭证',
  'instance.stopped': '停止网络实例',
}
const labels = computed(() => {
  const result = new Map<string, string>([
    ['admin', '管理员'],
    ['system', '系统'],
    ['global', '服务器设置'],
  ])
  for (const r of props.rooms || []) result.set(r.id, r.name)
  for (const d of props.devices || []) result.set(d.id, d.note || d.hostname)
  return result
})
const describe = (id: string) =>
  id
    .split('/')
    .map((part) => labels.value.get(part) || part || '—')
    .join(' / ')
const date = new Intl.DateTimeFormat('zh-CN', {
  year: 'numeric',
  month: '2-digit',
  day: '2-digit',
  hour: '2-digit',
  minute: '2-digit',
  second: '2-digit',
  hour12: false,
})
const entries = computed(() =>
  props.audit.map((entry) => {
    const t = Date.parse(entry.at)
    const at = Number.isFinite(t) ? date.format(t) : '—'
    const actor = describe(entry.actor)
    const target = describe(entry.target)
    const action = Object.hasOwn(actions, entry.action) ? actions[entry.action] : entry.action
    const index = [at, actor, target, action, entry.action, entry.actor, entry.target]
      .join(' ')
      .toLowerCase()
    return { entry, at, actor, target, action, index }
  }),
)
const filtered = computed(() => {
  const query = search.value.trim().toLowerCase()
  return entries.value.filter((row) => row.index.includes(query))
})
</script>

<template>
  <div class="audit-tools">
    <div class="input">
      <Search />
      <input
        v-model="search"
        type="search"
        data-testid="audit-search"
        aria-label="搜索操作记录"
        placeholder="搜索操作、设备或房间"
      />
    </div>
    <small>{{
      search.trim() ? '匹配 ' + filtered.length + ' 条' : '最近 ' + entries.length + ' 条记录'
    }}</small>
  </div>
  <div class="audit-table" role="table" aria-label="操作记录">
    <div class="audit-grid heading" role="row">
      <span role="columnheader">时间</span><span role="columnheader">操作人</span>
      <span role="columnheader">操作</span><span role="columnheader">对象</span>
    </div>
    <div
      v-for="row in filtered"
      :key="row.entry.id"
      class="audit-grid audit-event"
      data-testid="audit-entry"
      role="row"
    >
      <time role="cell" :datetime="row.entry.at">{{ row.at }}</time>
      <span role="cell" :title="row.entry.actor">{{ row.actor }}</span>
      <strong role="cell" :title="row.entry.action">{{ row.action }}</strong>
      <span role="cell" :title="row.entry.target">{{ row.target }}</span>
    </div>
    <p v-if="!filtered.length">{{ entries.length ? '没有匹配的操作记录' : '暂无操作记录' }}</p>
  </div>
</template>

<style scoped>
.audit-tools {
  display: flex;
  justify-content: space-between;
  gap: 16px;
  align-items: center;
}
.audit-tools small {
  white-space: nowrap;
}
.audit-tools .input {
  max-width: 298px;
  height: 39px;
  margin: 0;
}
.audit-table {
  border: 1px solid var(--hair);
  border-radius: 14px;
  overflow: hidden;
  margin-top: 18px;
}
.audit-grid {
  display: grid;
  align-items: center;
  grid-template-columns: 160px minmax(0, 0.9fr) 116px minmax(0, 1.45fr);
  gap: 14px;
  padding: 0 20px;
}
.heading {
  height: 44px;
  background: #f7f9fc;
  color: #738096;
  font-size: 12px;
}
.audit-event {
  border-top: 1px solid var(--hair);
  min-height: 57px;
  font-size: 13px;
  padding-block: 13px;
  line-height: 1.55;
  overflow-wrap: anywhere;
  user-select: text;
}
.audit-event:hover {
  background: #fafbff;
}
.audit-event time {
  color: #66748b;
  font-variant-numeric: tabular-nums;
  font-size: 12px;
}
.audit-event strong {
  font-weight: 500;
}
.audit-table p {
  text-align: center;
  padding: 48px 0;
}
@media (max-width: 760px) {
  .audit-grid {
    grid-template-columns: 94px minmax(0, 0.95fr) 95px minmax(0, 1.4fr);
    padding-inline: 14px;
    gap: 10px;
  }
}
@media (max-width: 490px) {
  .audit-grid {
    grid-template-columns: 78px repeat(3, minmax(0, 1fr));
    gap: 6px;
    padding-inline: 8px;
  }
  .audit-tools small {
    display: none;
  }
}
</style>
