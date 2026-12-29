<script setup lang="ts">
import { computed, nextTick, ref } from 'vue'
import {
  Ban,
  ChevronRight,
  Monitor,
  Plus,
  Search,
  ShieldCheck,
  ShieldOff,
  Smartphone,
  Tablet,
  Undo2,
  X,
} from '@lucide/vue'
import type { AdminDevice, AdminRoom, Mutation } from './types'

const props = defineProps<{
  devices: AdminDevice[]
  rooms: AdminRoom[]
  busy: boolean
  owner: boolean
  mutate: Mutation
}>()
const search = ref('')
const filter = ref('全部')
const name = (device: AdminDevice) => device.note || device.hostname
const status = (device: AdminDevice) =>
  device.blocked ? '已拉黑' : device.online ? '在线' : '离线'
const icon = (d: AdminDevice) =>
  /ipad|tablet/i.test(d.platform + d.hostname)
    ? Tablet
    : /iphone|android|ios/i.test(d.platform)
      ? Smartphone
      : Monitor
const assignments = computed(() => {
  const map = new Map<string, AdminRoom[]>()
  for (const r of props.rooms) {
    for (const m of r.members) {
      if (!map.has(m.device_id)) map.set(m.device_id, [])
      map.get(m.device_id)!.push(r)
    }
  }
  return map
})
const assigned = (id: string) => assignments.value.get(id) || []
const shown = computed(() => {
  const query = search.value.trim().toLowerCase()
  return props.devices.filter((d) => {
    if (filter.value === '待分配' && (d.blocked || assigned(d.id).length)) return false
    if (filter.value === '管理员' && !d.admin) return false
    if (['已拉黑', '在线', '离线'].includes(filter.value) && status(d) !== filter.value)
      return false
    return [d.note, d.hostname, d.platform, d.id, ...assigned(d.id).map((r) => r.name)]
      .join(' ')
      .toLowerCase()
      .includes(query)
  })
})

const modal = ref<HTMLDialogElement>()
const edit = ref<AdminDevice>()
const mode = ref<'note' | 'admin' | 'blocked' | 'assign' | 'reset'>('note')
const note = ref('')
const roomId = ref('')
const error = ref('')
const current = computed(() => props.devices.find((d) => d.id === edit.value?.id))
const changed = computed(() => note.value.trim() !== (edit.value?.note || ''))
const grantTitle = computed(() => (edit.value?.admin ? '取消管理员权限' : '设为管理员设备'))
const blockTitle = computed(() => (edit.value?.blocked ? '解除拉黑' : '拉黑设备'))
const title = computed(
  () =>
    ({ note: '设备详情', admin: grantTitle.value, blocked: blockTitle.value, assign: '分配房间', reset: '重置管理员初始密码' })[
      mode.value
    ],
)
const observing = computed(() =>
  assigned(edit.value?.id || '').some((r) =>
    r.members.some((m) => m.device_id === edit.value?.id && m.role === 'observer'),
  ),
)
const available = computed(() =>
  props.rooms.filter(
    (r) =>
      r.enabled &&
      !r.deleting &&
      (!r.expires_at || Date.parse(r.expires_at) > Date.now()) &&
      (r.type !== 'admin' || edit.value?.admin) &&
      r.members.length < r.max_members &&
      !r.members.some((m) => m.device_id === edit.value?.id),
  ),
)
const canSubmit = computed(() => {
  if (props.busy || !current.value || !edit.value) return false
  if (mode.value === 'assign') return available.value.some((r) => r.id === roomId.value)
  if (mode.value === 'admin' && observing.value && !edit.value.admin) return false
  if ((mode.value === 'admin' || mode.value === 'reset') && !props.owner) return false
  return mode.value !== 'note' || changed.value
})
function select(action: typeof mode.value) {
  mode.value = action
  error.value = roomId.value = ''
}
async function open(d: AdminDevice) {
  edit.value = { ...d }
  note.value = d.note || ''
  select('note')
  await nextTick()
  modal.value?.showModal()
}
async function save() {
  const d = edit.value,
    latest = current.value
  if (!d || !latest || !canSubmit.value) return
  if (
    latest.blocked !== d.blocked ||
    latest.admin !== d.admin ||
    (mode.value === 'note' && latest.note !== d.note)
  ) {
    error.value = '设备状态已变化，请关闭后重新打开。'
    return
  }
  const ok =
    mode.value === 'assign'
      ? await props.mutate('rooms/' + roomId.value + '/members/' + d.id, 'PUT', { role: 'member' })
      : await props.mutate('devices/' + d.id, 'PATCH', mode.value === 'reset' ? { reset_admin_password: true } : {
          [mode.value]: mode.value === 'note' ? note.value.trim() : !d[mode.value],
        })
  if (ok) modal.value?.close()
  else error.value = '操作失败，请检查当前权限和设备状态后重试。'
}
</script>

<template>
  <div class="device-tools">
    <div class="input">
      <Search />
      <input
        v-model="search"
        type="search"
        data-testid="device-search"
        aria-label="搜索设备"
        placeholder="搜索设备、备注或房间"
      />
    </div>
    <select v-model="filter" aria-label="筛选设备" data-testid="device-filter">
      <option
        v-for="f in ['全部', '在线', '离线', '待分配', '管理员', '已拉黑']"
        :key="f"
        :value="f"
      >
        {{ f === '全部' ? '全部设备' : f }}
      </option>
    </select>
    <small>共 {{ shown.length }} 台</small>
  </div>
  <div class="device-table">
    <div class="device-grid heading">
      <span>设备</span><span>状态</span><span>已加入的房间</span><span>设备权限</span>
    </div>
    <button
      v-for="d in shown"
      :key="d.id"
      class="device-grid device-row"
      data-testid="device-row"
      @click="open(d)"
    >
      <span class="device-identity">
        <span class="tile"><component :is="icon(d)" /></span>
        <span class="device-text">
          <strong :title="name(d)">{{ name(d) }}</strong>
          <small>{{ d.note ? d.hostname : d.platform || '未知平台' }}</small>
        </span>
      </span>
      <span class="device-status" :class="{ online: d.online && !d.blocked, warn: d.blocked }">
        <i class="dot" :class="{ ok: d.online && !d.blocked }" />{{ status(d) }}
      </span>
      <span
        v-if="assigned(d.id).length"
        class="device-rooms"
        :title="
          assigned(d.id)
            .map((r) => r.name)
            .join('、')
        "
      >
        <span>{{ assigned(d.id)[0].name }}</span>
        <small v-if="assigned(d.id).length > 1">+{{ assigned(d.id).length - 1 }}</small>
      </span>
      <small v-else>{{ d.blocked ? '—' : '待分配' }}</small>
      <span v-if="d.admin" class="device-admin"><ShieldCheck />管理员</span>
      <span v-else>普通设备</span>
      <ChevronRight class="device-go" />
    </button>
    <p v-if="!shown.length" class="no-devices">
      {{ devices.length ? '没有匹配的设备' : '还没有设备报到' }}
    </p>
  </div>

  <dialog
    ref="modal"
    aria-labelledby="device-title"
    @cancel="busy && $event.preventDefault()"
    @close="edit = undefined"
  >
    <form v-if="edit" class="dialog-body" @submit.prevent="save">
      <button
        type="button"
        class="icon-btn close"
        aria-label="关闭"
        :disabled="busy"
        @click="modal?.close()"
      >
        <X />
      </button>
      <h2 id="device-title">{{ title }}</h2>
      <div class="device-identity">
        <span class="tile"><component :is="icon(edit)" /></span>
        <span class="device-text"
          ><strong>{{ name(edit) }}</strong>
          <small>{{
            [edit.platform, edit.hostname, status(edit)].filter(Boolean).join(' · ')
          }}</small>
        </span>
      </div>
      <template v-if="mode === 'note'">
        <p v-if="edit.admin && edit.admin_credential_state !== 'ready'" class="hint">{{ edit.admin_credential_state === 'uninitialized' ? '独立密码待初始化' : '初始密码待修改' }}</p>
        <p class="stamp">
          上次在线
          {{
            edit.last_seen
              ? new Date(edit.last_seen).toLocaleString('zh-CN', { hour12: false })
              : '暂无记录'
          }}
        </p>
        <label
          >设备备注
          <span class="input"
            ><input
              v-model="note"
              data-testid="device-note"
              maxlength="100"
              :placeholder="edit.hostname"
              :disabled="busy"
          /></span>
        </label>
        <p v-if="changed" class="hint">
          请先保存备注，或<button
            type="button"
            :disabled="busy"
            class="undo"
            @click="note = edit.note || ''"
          >
            撤销修改</button
          >。
        </p>
        <template v-if="!edit.blocked">
          <p v-if="!changed" class="hint">
            {{
              assigned(edit.id).length
                ? '已加入 ' +
                  assigned(edit.id)
                    .map((r) => r.name)
                    .join('、')
                : '尚未分配房间'
            }}
          </p>
          <button
            type="button"
            class="option"
            :disabled="busy || changed"
            data-testid="device-assign"
            @click="select('assign')"
          >
            <Plus />分配房间<ChevronRight />
          </button>
          <button
            type="button"
            class="option"
            v-if="owner"
            data-testid="device-grant"
            :disabled="busy || changed"
            @click="select('admin')"
          >
            <component :is="edit.admin ? ShieldOff : ShieldCheck" />{{ grantTitle }}<ChevronRight />
          </button>
          <button v-if="owner && edit.admin" type="button" class="option" :disabled="busy || changed" @click="select('reset')">
            <ShieldCheck />{{ edit.admin_credential_state === 'uninitialized' ? '生成独立初始密码' : '重置初始密码' }}<ChevronRight />
          </button>
        </template>
        <button
          type="button"
          class="option"
          data-testid="device-block"
          :class="{ danger: !edit.blocked }"
          :disabled="busy || changed"
          @click="select('blocked')"
        >
          <component :is="edit.blocked ? Undo2 : Ban" />{{ blockTitle }}<ChevronRight />
        </button>
      </template>
      <template v-else-if="mode === 'assign'">
        <label v-if="available.length"
          >以普通成员身份加入
          <select v-model="roomId" data-testid="device-assignment-room" :disabled="busy" required>
            <option disabled value="">选择房间</option>
            <option v-for="r in available" :key="r.id" :value="r.id">{{ r.name }}</option>
          </select>
        </label>
        <p v-else class="hint">暂时没有这台设备可加入的房间。</p>
      </template>
      <p v-else-if="mode === 'reset'" class="hint">重置将使该设备旧密码及管理会话失效，并生成一个仅显示一次的新初始密码。</p>
      <p v-else-if="mode === 'admin'" class="hint">
        {{
          edit.admin
            ? '此设备将失去管理权限，并退出所有管理房。'
            : observing
              ? '请先在房间中解除此设备的观察者身份。'
              : '此设备可以主动访问普通成员并加入管理房。请仅授权可信设备。此权限不包含服务器管理登录。'
        }}
      </p>
      <p v-else class="hint">
        {{
          edit.blocked
            ? '解除后允许设备重新接入。原有房间和管理权限需重新分配。'
            : '此设备将退出所有房间并失去管理权限。解除拉黑后，这些权限不会自动恢复。'
        }}
      </p>
      <p v-if="!current" role="alert">设备已移除，请关闭此窗口。</p>
      <p v-else-if="error" role="alert">{{ error }}</p>
      <div class="device-actions">
        <button
          type="button"
          class="outline"
          :disabled="busy"
          @click="mode === 'note' ? modal?.close() : select('note')"
        >
          取消
        </button>
        <button
          type="submit"
          class="primary"
          :class="{ destructive: mode === 'blocked' && !edit.blocked }"
          data-testid="device-confirm"
          :disabled="!canSubmit"
        >
          {{ mode === 'note' ? '保存备注' : mode === 'assign' ? '确认分配' : '确认' + title }}
        </button>
      </div>
    </form>
  </dialog>
</template>

<style scoped>
.device-tools,
.device-identity,
.device-rooms,
.device-admin,
.device-status,
.device-actions {
  display: flex;
  align-items: center;
  gap: 10px;
}
.device-tools .input {
  margin: 0;
  max-width: 298px;
  height: 39px;
}
.device-tools small {
  margin-left: auto;
  white-space: nowrap;
}
select {
  border: 1px solid #d8dee8;
  border-radius: 9px;
  padding: 0 10px;
  height: 39px;
  font: inherit;
  background: white;
  color: inherit;
}
.device-tools select {
  flex-shrink: 0;
}
label select {
  display: block;
  width: 100%;
  margin-top: 9px;
}
.device-table {
  border: 1px solid var(--hair);
  border-radius: 14px;
  overflow: hidden;
  margin-top: 18px;
}
.device-grid {
  display: grid;
  grid-template-columns: minmax(0, 1.6fr) 0.68fr minmax(0, 1fr) 88px 16px;
  gap: 14px;
  padding: 0 20px;
  align-items: center;
}
.heading {
  height: 44px;
  background: #f7f9fc;
  color: #738096;
  font-size: 12px;
}
.device-row {
  width: 100%;
  text-align: left;
  border-radius: 0;
  border-top: 1px solid var(--hair);
  min-height: 74px;
  font-size: 13px;
}
.device-row:hover {
  background: #fafbff;
}
.device-row:focus-visible {
  outline-offset: -3px;
}
.device-identity .tile {
  width: 38px;
  height: 38px;
  border-radius: 10px;
}
.device-identity .tile svg {
  width: 19px;
}
.device-text,
.device-rooms,
.device-identity {
  min-width: 0;
}
.device-text > *,
.device-rooms span {
  display: block;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}
.device-text strong {
  font-size: 14px;
}
.device-text small {
  font-size: 12px;
  margin-top: 3px;
}
.device-status,
.device-admin {
  gap: 7px;
  white-space: nowrap;
}
.device-status {
  color: var(--muted);
}
.online {
  color: var(--green);
}
.warn {
  color: #c74646;
}
.warn .dot {
  background: #d65a5a;
}
.device-admin {
  color: var(--blue);
}
.device-go {
  color: #96a4b7;
}
.no-devices {
  text-align: center;
  padding: 48px 0;
}
.stamp {
  margin-top: 10px;
}
.option:disabled {
  opacity: 0.48;
}
.undo {
  color: var(--blue);
  padding: 0 2px;
}
.device-actions {
  justify-content: flex-end;
  margin-top: 24px;
}
.primary.destructive {
  background: #c74646;
}
@media (max-width: 760px) {
  .device-grid {
    grid-template-columns: minmax(0, 1.5fr) 66px minmax(0, 1fr) 76px 15px;
    gap: 9px;
    padding-inline: 13px;
  }
}
@media (max-width: 585px) {
  .device-grid {
    grid-template-columns: minmax(0, 1fr) 65px 72px 15px;
  }
  .device-grid > :nth-child(3),
  .device-identity .tile {
    display: none;
  }
  .device-tools small {
    display: none;
  }
}
</style>
