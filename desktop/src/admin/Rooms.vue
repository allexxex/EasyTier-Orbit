<script setup lang="ts">
import { computed, nextTick, ref, watch } from 'vue'
import {
  ArrowLeft,
  CirclePause,
  CirclePlay,
  Pencil,
  Plus,
  Search,
  Trash2,
  UserMinus,
  UserPlus,
  Users,
  Link2,
} from '@lucide/vue'
import type { AdminRoom, AdminDevice, Member, Mutation, Role } from './types'
import {
  available,
  cover,
  covers,
  deviceName,
  expired,
  kinds,
  memberStates,
  roles,
  running,
  state,
} from './RoomModel'
import RoomEditor from './RoomEditor.vue'
import RoomRules from './RoomRules.vue'
import { copyInvitation } from '../invites'
import { origin } from '../api'

const props = defineProps<{
  rooms: AdminRoom[]
  devices: AdminDevice[]
  busy: boolean
  mutate: Mutation
  deviceOrigin: string
  adminOrigin: string
  subnetAvoidance: boolean
  failure: string
}>()
const emit = defineEmits<{notify:[text:string]}>()
const inviteDevice = ref('')
const copying = ref(false)
async function share(r:AdminRoom) {
  if (copying.value || !r.room_code || !r.self_join || !available(r) || r.type === 'admin') return
  copying.value=true
  try {
    const base = origin(props.deviceOrigin || inviteDevice.value)
    if (!base.startsWith('https://') || base === props.adminOrigin.replace(/\.(?=:\d+$|$)/, '')) throw Error('invalid_server')
    await copyInvitation(base, r.room_code)
    emit('notify','已复制邀请链接，未包含密码')
  } catch(e) {
    emit('notify',String(e).includes('server') ? '请填写独立的 HTTPS 设备接入地址' : '无法复制，请检查剪贴板权限')
  } finally { copying.value=false }
}
const search = ref('')
const filtered = computed(() => {
  const query = search.value.trim().toLowerCase()
  return props.rooms.filter((r) =>
    [r.name, r.room_code, r.subnet, kinds[r.type]].join(' ').toLowerCase().includes(query),
  )
})
const editor = ref<string | null>(null)
const editing = computed(() => props.rooms.find((r) => r.id === editor.value))
const selected = ref('')
const room = computed(() => props.rooms.find((r) => r.id === selected.value))
const deviceMap = computed(() => new Map(props.devices.map((d) => [d.id, d])))
function nameOf(id: string) {
  const d = deviceMap.value.get(id)
  return d ? deviceName(d) : id
}
const showingRules = ref(false)
const device = ref('')
const role = ref<Role>('member')
const candidates = computed(() => {
  const r = room.value
  if (!r || !available(r) || r.members.length >= r.max_members) return []
  const assigned = new Set(r.members.map((m) => m.device_id))
  return props.devices.filter((d) => !d.blocked && !assigned.has(d.id) && (r.type !== 'admin' || d.admin))
})
const choice = computed(() => candidates.value.find((d) => d.id === device.value))
watch(choice, (d) => {
  if (!d) device.value = ''
  if (!d || (d.admin && role.value === 'observer')) role.value = 'member'
})
function open(id: string) {
  inviteDevice.value = ''
  selected.value = id
  showingRules.value = false
  device.value = ''
  role.value = 'member'
}
async function add() {
  if (
    !props.busy &&
    room.value &&
    choice.value &&
    (await props.mutate('rooms/' + room.value.id + '/members/' + choice.value.id, 'PUT', {
      role: role.value,
    }))
  ) {
    device.value = ''
    role.value = 'member'
  }
}
function changeRole(r: AdminRoom, m: Member, e: Event) {
  const el = e.target as HTMLSelectElement
  const next = el.value
  el.value = m.role
  if (!props.busy && next !== m.role && available(r)) {
    void props.mutate('rooms/' + r.id + '/members/' + m.device_id, 'PUT', { role: next })
  }
}
type Confirmation = { room: AdminRoom; action: 'delete' | 'pause' | 'resume' | 'remove'; device: string }
const pending = ref<Confirmation>()
const confirmDialog = ref<HTMLDialogElement>()
const verbs = { delete: '删除房间', pause: '暂停房间', resume: '启用房间', remove: '移出成员' }
const explanation = {
  delete: '所有成员将失去访问权限，房间及配置无法恢复。',
  pause: '所有成员将暂时断开连接，已有成员和设置会保留。',
  resume: '已启用连接的成员可以重新接入该房间。',
  remove: '该设备将失去访问权限，需由管理员重新分配才能加入。',
}
async function ask(r: AdminRoom, action: Confirmation['action'], id = '') {
  if (props.busy || r.deleting) return
  pending.value = { room: r, action, device: id }
  await nextTick()
  confirmDialog.value?.showModal()
}
async function confirmChange() {
  const c = pending.value
  if (!c || props.busy) return
  const r = props.rooms.find((r) => r.id === c.room.id)
  pending.value = undefined
  if (!r || r.deleting) return
  const path = 'rooms/' + r.id
  if (c.action === 'remove') {
    if (r.members.some((m) => m.device_id === c.device))
      await props.mutate(path + '/members/' + c.device, 'DELETE')
  } else if (c.action === 'delete') {
    if ((await props.mutate(path, 'DELETE')) && selected.value === r.id) open('')
  } else if (r.enabled === c.room.enabled)
    await props.mutate(path, 'PATCH', { enabled: c.action === 'resume' })
}
function closeEditor() {
  editor.value = null
}
watch(
  () => props.rooms,
  (rooms) => {
    if (selected.value && !room.value) open('')
    if (editor.value && !editing.value) closeEditor()
    if (pending.value && !rooms.some((r) => r.id === pending.value?.room.id && !r.deleting))
      pending.value = undefined
  },
)
</script>

<template>
  <section class="admin-rooms">
    <template v-if="!room">
      <div class="toolbar">
        <div class="input finder">
          <Search /><input
            type="search"
            v-model="search"
            aria-label="搜索房间"
            placeholder="搜索房间名称或房间号"
          />
        </div>
        <button class="primary" data-testid="room-create" :disabled="busy" @click="editor = ''">
          <Plus />创建房间
        </button>
      </div>
      <div class="rooms room-table" v-if="filtered.length">
        <div class="room-grid labels">
          <span>房间名称</span><span>房间号</span><span class="subnet">虚拟网段</span
          ><span>在线 / 成员</span><span>操作</span>
        </div>
        <div v-for="r in filtered" :key="r.id" class="room-grid entry" data-testid="admin-room">
          <button class="identity" data-testid="room-members" @click="open(r.id)" :title="r.name">
            <span class="tile" :class="cover(r)"><component :is="covers[cover(r)].icon" /></span>
            <span class="room-name">
              <strong>{{ r.name }}</strong>
              <small
                ><i
                  class="dot"
                  :class="{
                    ok: available(r) && r.issuer === 'ready',
                    pendingDot: available(r) && r.issuer !== 'ready',
                  }"
                />{{ state(r) }} · {{ kinds[r.type] }}</small
              >
            </span>
          </button>
          <span v-if="r.self_join && r.room_code" class="number" title="选中后按 Ctrl+C 复制">{{r.room_code}}<small v-if="r.code_only">免密</small></span>
          <small v-else>仅分配</small>
          <span class="subnet">{{ r.subnet }}</span>
          <button class="metric" @click="open(r.id)" :aria-label="r.name + ' 的成员'">
            <Users />{{ running(r) }} / {{ r.members.length }}
          </button>
          <div class="actions">
            <button
              class="icon-btn"
              data-testid="room-edit"
              title="编辑房间"
              :aria-label="'编辑 ' + r.name"
              :disabled="busy || r.deleting"
              @click="editor = r.id"
            >
              <Pencil />
            </button>
            <button
              class="icon-btn"
              data-testid="room-pause"
              :title="expired(r) ? '请先编辑到期时间' : r.enabled ? '暂停房间' : '启用房间'"
              :aria-label="(r.enabled ? '暂停 ' : '启用 ') + r.name"
              :disabled="busy || r.deleting || expired(r)"
              @click="ask(r, r.enabled ? 'pause' : 'resume')"
            >
              <CirclePause v-if="r.enabled" /><CirclePlay v-else />
            </button>
            <button
              class="icon-btn remove"
              data-testid="room-delete"
              title="删除房间"
              :aria-label="'删除 ' + r.name"
              :disabled="busy || r.deleting"
              @click="ask(r, 'delete')"
            >
              <Trash2 />
            </button>
          </div>
        </div>
      </div>
      <div v-else class="empty-state">
        <h3>{{ rooms.length ? '没有匹配的房间' : '还没有房间' }}</h3>
        <button v-if="rooms.length" class="text-btn" @click="search = ''">清空搜索</button>
        <p v-else>创建房间后，可以分配已报到的设备。</p>
      </div>
    </template>

    <template v-else>
      <div class="toolbar">
        <button class="icon-btn" data-testid="room-back" aria-label="返回房间列表" @click="open('')">
          <ArrowLeft />
        </button>
        <div class="detail-name">
          <h2 :title="room.name">{{ room.name }}</h2>
          <p>
            {{ kinds[room.type] }} · {{ state(room) }} · {{ room.subnet }} · {{ room.members.length }} /
            {{ room.max_members }} 人
          </p>
        </div>
        <button class="outline" :disabled="busy || room.deleting" @click="editor = room.id">
          <Pencil />编辑房间
        </button>
      </div>
      <p v-if="room.pending_revocations || room.issuer === 'retrying'" class="delivery">
        {{
          room.pending_revocations
            ? room.pending_revocations + ' 项权限撤销中'
            : '配置同步失败，服务端正在重试。'
        }}
      </p>
      <div class="invite-row" v-if="room.self_join && room.room_code && available(room) && room.type !== 'admin'">
        <span v-if="deviceOrigin" :title="deviceOrigin">{{room.code_only ? '仅凭房间号加入' : '需房间密码'}} · {{deviceOrigin}}</span>
        <div v-else class="input"><input v-model="inviteDevice" placeholder="输入 HTTPS 设备接入地址" aria-label="邀请使用的设备接入地址" autocomplete="off" /></div>
        <button class="outline" data-testid="share-room" :disabled="copying || !(deviceOrigin || inviteDevice.trim())" @click="share(room)">
          <Link2/>复制邀请链接
        </button>
      </div>
      <div class="segments">
        <button :aria-pressed="!showingRules" @click="showingRules = false">
          房间成员 {{ room.members.length }}
        </button>
        <button :aria-pressed="showingRules" @click="showingRules = true">
          访问规则 {{ room.rules.length }}
        </button>
      </div>
      <RoomRules v-if="showingRules" :room="room" :busy="busy" :mutate="mutate" :name-of="nameOf" />
      <template v-else>
        <form class="assignment" @submit.prevent="add">
          <select
            data-testid="room-add-device"
            aria-label="选择设备"
            v-model="device"
            :disabled="busy || !candidates.length"
          >
            <option value="" disabled>
              {{
                !available(room)
                  ? '房间当前无法分配'
                  : room.members.length >= room.max_members
                    ? '房间已满'
                    : candidates.length
                      ? '选择已报到的设备'
                      : '没有可分配的设备'
              }}
            </option>
            <option v-for="d in candidates" :key="d.id" :value="d.id">
              {{ deviceName(d) }} · {{ d.id.slice(0, 6) }}
            </option>
          </select>
          <select
            data-testid="room-add-role"
            aria-label="分配角色"
            v-model="role"
            :disabled="busy || !choice"
          >
            <option
              v-for="(name, key) in roles"
              :key="key"
              :value="key"
              :disabled="key === 'observer' && choice?.admin"
            >
              {{ name }}
            </option>
          </select>
          <button class="primary" data-testid="room-add" :disabled="busy || !choice">
            <UserPlus />添加成员
          </button>
        </form>
        <div class="rooms room-table" v-if="room.members.length">
          <div class="member-grid labels">
            <span>设备</span><span>虚拟 IP</span><span>下发状态</span><span>角色</span><span>移出</span>
          </div>
          <div class="member-grid entry" v-for="m in room.members" :key="m.device_id">
            <div class="member-name">
              <strong :title="nameOf(m.device_id)">{{ nameOf(m.device_id) }}</strong>
              <p>
                {{ m.joined_via === 'code' ? '房间号加入' : '管理员分配' }} · {{ m.device_id.slice(0, 6) }}
              </p>
            </div>
            <span class="number">{{ m.virtual_ip }}</span>
            <div :class="{ active: m.status === 'running' }">{{ memberStates[m.status] || '待同步' }}</div>
            <select
              data-testid="room-role"
              :aria-label="nameOf(m.device_id) + ' 的角色'"
              :value="m.role"
              @change="changeRole(room, m, $event)"
              :disabled="busy || !available(room)"
            >
              <option
                v-for="(label, key) in roles"
                :key="key"
                :value="key"
                :disabled="key === 'observer' && deviceMap.get(m.device_id)?.admin"
              >
                {{ label }}
              </option>
            </select>
            <button
              class="icon-btn remove"
              data-testid="room-remove"
              title="移出成员"
              :aria-label="'移出 ' + nameOf(m.device_id)"
              :disabled="busy || room.deleting"
              @click="ask(room, 'remove', m.device_id)"
            >
              <UserMinus />
            </button>
          </div>
        </div>
        <div class="empty-state" v-else>
          <p>{{ room.type === 'admin' ? '管理房只能分配管理员设备。' : '当前房间还没有成员。' }}</p>
        </div>
      </template>
    </template>

    <RoomEditor v-if="editor !== null" :room="editing" :busy="busy" :mutate="mutate"
      :subnet-avoidance="subnetAvoidance" :failure="failure" @close="closeEditor" />
    <dialog
      v-if="pending"
      ref="confirmDialog"
      aria-labelledby="room-confirm-title"
      @cancel.prevent="pending = undefined"
    >
      <div class="dialog-body">
        <h2 id="room-confirm-title">{{ verbs[pending.action] }}</h2>
        <strong class="subject"
          >{{ pending.room.name }}{{ pending.device ? ' · ' + nameOf(pending.device) : '' }}</strong
        >
        <p>{{ explanation[pending.action] }}</p>
        <div class="confirm-buttons">
          <button class="outline" autofocus @click="pending = undefined">取消</button>
          <button
            data-testid="room-confirm"
            class="primary"
            :class="{ destructive: ['remove', 'delete'].includes(pending.action) }"
            :disabled="busy"
            @click="confirmChange"
          >
            {{ verbs[pending.action] }}
          </button>
        </div>
      </div>
    </dialog>
  </section>
</template>

<style scoped>
.invite-row {display:flex;align-items:center;gap:12px;margin:0 0 16px;font-size:13px;color:var(--muted)}
.invite-row > span,.invite-row .input {flex:1; min-width:0;white-space:nowrap;text-overflow:ellipsis;overflow:hidden}
.invite-row .outline {flex:none;height:35px;font-size:13px}
.number small {display:block;color:var(--green);font-size:11px}
.admin-rooms {
  container-type: inline-size;
  padding-bottom: 20px;
}
.toolbar,
.actions,
.segments,
.confirm-buttons {
  display: flex;
  align-items: center;
}
.toolbar {
  gap: 12px;
  justify-content: space-between;
}
.toolbar > button {
  flex: none;
}
.finder {
  margin: 0;
  height: 38px;
  width: min(48%, 300px);
  border-radius: 9px;
}
.room-table {
  margin-top: 17px;
}
.room-grid,
.member-grid {
  display: grid;
  align-items: center;
  grid-template-columns: minmax(0, 1.6fr) minmax(78px, 0.8fr) minmax(122px, 1fr) minmax(80px, 0.7fr) 102px;
  gap: 12px;
  padding: 0 18px;
}
.entry {
  min-height: 78px;
  font-size: 13px;
}
.actions {
  justify-content: flex-end;
}
.actions svg,
.toolbar button svg {
  width: 16px;
  height: 16px;
}
.icon-btn:disabled {
  opacity: 0.38;
}
.room-grid.labels > span:last-child {
  text-align: center;
}
.metric {
  font-size: 13px;
}
.identity {
  gap: 12px;
}
.tile {
  width: 41px;
  height: 41px;
}
.tile svg {
  width: 21px;
  height: 21px;
}
.number,
.subnet {
  user-select: all;
  font-variant-numeric: tabular-nums;
}
.number {
  font-weight: 550;
}
.remove:enabled:hover {
  color: #c24343;
  background: #fff0f0;
}
.subject {
  display: block;
  overflow-wrap: anywhere;
  margin-bottom: 8px;
}
.confirm-buttons {
  justify-content: flex-end;
  gap: 9px;
  margin-top: 24px;
}
.destructive {
  background: #d84346;
}
.destructive:hover:enabled {
  background: #b23638;
}
.empty-state {
  text-align: center;
  padding: 52px 0;
}
.empty-state p {
  margin-top: 8px;
}
.detail-name {
  flex: 1;
  min-width: 0;
}
.detail-name h2,
.member-name strong {
  display: block;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.detail-name p,
.member-name p {
  margin-top: 3px;
  font-size: 12px;
}
.delivery {
  color: #9d7026;
  margin-top: 12px;
}
.segments {
  width: max-content;
  background: #f2f5f9;
  padding: 3px;
  border-radius: 10px;
  margin: 21px 0;
}
.segments button {
  padding: 8px 14px;
  font-size: 13px;
  color: #66748a;
  font-weight: 500;
}
.segments [aria-pressed='true'] {
  background: white;
  color: var(--blue);
  box-shadow: 0 1px 4px #1d2e4516;
}
.assignment {
  display: grid;
  grid-template-columns: minmax(0, 1fr) 112px auto;
  gap: 10px;
}
select {
  border: 1px solid #d8dee8;
  border-radius: 8px;
  background: white;
  padding: 0 9px;
  height: 38px;
  min-width: 0;
  color: inherit;
  font: inherit;
}
select:focus-visible {
  outline: 2px solid #98aaff;
}
select:disabled {
  color: var(--muted);
  background: #fafbfd;
}
.member-grid {
  grid-template-columns: minmax(0, 1.5fr) minmax(112px, 1fr) minmax(70px, 0.8fr) 95px 34px;
}
.member-grid select {
  height: 32px;
}
.member-grid.entry {
  min-height: 66px;
}
@container (max-width:740px) {
  .room-grid {
    grid-template-columns: minmax(0, 1fr) 84px 83px 102px;
    padding: 0 12px;
    gap: 8px;
  }
  .room-grid .subnet {
    display: none;
  }
  .member-grid {
    padding: 0 12px;
    gap: 8px;
  }
  .room-name strong {
    font-size: 14px;
  }
  .identity {
    gap: 8px;
  }
}
@container (max-width:550px) {
  .room-grid {
    grid-template-columns: minmax(0, 1fr) 82px 102px;
  }
  .room-grid > :nth-child(4),
  .room-grid .tile,
  .member-grid > :nth-child(3) {
    display: none;
  }
  .member-grid {
    grid-template-columns: minmax(0, 1fr) 111px 85px 34px;
  }
}
</style>
