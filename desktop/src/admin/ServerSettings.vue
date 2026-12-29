<script setup lang="ts">
import { computed, nextTick, ref, watch } from 'vue'
import { KeyRound, Network, Plus, RadioTower, Trash2, X } from '@lucide/vue'
import { errors, type Settings, type Relay, type RelayObservation, type Mutation } from './types'

type DefaultsPatch = Partial<Pick<Settings, 'subnet_pool' | 'peers' | 'relay_transport'>>
const props = defineProps<{
  settings: Settings
  relay: Relay
  busy: boolean
  mutate: Mutation
  failure?: string
}>()
const peers = ref<string[]>([])
const subnet = ref('')
const transport = ref<Settings['relay_transport']>()
const hasTransport = computed(
  () => props.settings.relay_transport === 'dual' || props.settings.relay_transport === 'tcp',
)
const baseline = ref('')
const defaults = computed(() =>
  JSON.stringify([
    props.settings.subnet_pool,
    props.settings.peers,
    props.settings.relay_transport,
  ]),
)
const draft = computed(() =>
  JSON.stringify([subnet.value.trim(), peers.value.map((p) => p.trim()), transport.value]),
)
const dirty = computed(() => draft.value !== baseline.value)
const conflict = computed(() => defaults.value !== baseline.value)
const duplicatePeers = computed(() => {
  const addresses = peers.value.map((p) => p.trim().toLowerCase()).filter(Boolean)
  return new Set(addresses).size !== addresses.length
})
const required = computed(() => props.settings.registration_password_required)
const mode = ref<'disable' | 'enable' | 'change' | 'defaults' | 'maintenance'>('defaults')
const relays = computed(() =>
  Array.isArray(props.settings.relay_maintenance) && Array.isArray(props.settings.relay_status)
    ? props.settings.relay_status
    : [],
)
const available = computed(() => relays.value.filter((r) => !r.maintenance).length)
// Live measurements can change while the confirmation is open. Only configuration changes invalidate it.
const relayRevision = computed(() =>
  JSON.stringify([
    props.settings.peers,
    props.settings.relay_maintenance,
    props.settings.relay_maintenance_revision,
  ]),
)
const pending = ref<{ address: string; enter: boolean; revision: string }>()
const relayStale = computed(() => {
  const item = pending.value
  return (
    !item ||
    item.revision !== relayRevision.value ||
    dirty.value ||
    conflict.value ||
    !relays.value.some((r) => r.address === item.address && r.maintenance !== item.enter) ||
    (item.enter && available.value <= 1)
  )
})
function changeMaintenance(r: RelayObservation) {
  if (props.busy || dirty.value || conflict.value || (!r.maintenance && available.value <= 1))
    return
  pending.value = { address: r.address, enter: !r.maintenance, revision: relayRevision.value }
  void open('maintenance')
}
const modal = ref<HTMLDialogElement>()
const password = ref<HTMLInputElement>()
const error = ref('')
const heading = computed(
  () =>
    ({
      disable: '关闭报到密码',
      enable: '开启报到密码',
      change: '修改报到密码',
      defaults: '保存新房间默认设置',
      maintenance: pending.value?.enter ? '进入维护' : '退出维护',
    })[mode.value],
)
const patch = computed(() => {
  const normalized = peers.value.map((p) => p.trim())
  const changes: DefaultsPatch = {}
  if (subnet.value.trim() !== props.settings.subnet_pool) changes.subnet_pool = subnet.value.trim()
  if (JSON.stringify(normalized) !== JSON.stringify(props.settings.peers))
    changes.peers = normalized
  if (hasTransport.value && transport.value && transport.value !== props.settings.relay_transport)
    changes.relay_transport = transport.value
  return changes
})
const isPassword = computed(() => mode.value === 'enable' || mode.value === 'change')

function reset() {
  baseline.value = defaults.value
  peers.value = [...props.settings.peers]
  subnet.value = props.settings.subnet_pool
  transport.value = props.settings.relay_transport
}
watch(
  defaults,
  () => {
    if (!baseline.value || !dirty.value || draft.value === defaults.value) reset()
  },
  { immediate: true },
)
watch(required, () => {
  if ((isPassword.value || mode.value === 'disable') && !props.busy) modal.value?.close()
})

function clear() {
  if (password.value) password.value.value = ''
  error.value = ''
}
async function open(action: typeof mode.value) {
  if (props.busy) return
  if (action === 'defaults' && (!dirty.value || conflict.value || duplicatePeers.value)) return
  clear()
  mode.value = action
  await nextTick()
  modal.value?.showModal()
  password.value?.focus()
}

async function confirm() {
  if (props.busy) return
  let changes: DefaultsPatch & {
    registration_password?: string
    relay_maintenance?: string[]
    relay_maintenance_revision?: string
  }
  if (mode.value === 'defaults') {
    if (conflict.value || !dirty.value) return
    changes = patch.value
  } else if (mode.value === 'maintenance') {
    const item = pending.value
    if (relayStale.value || !item) return
    const held = props.settings.relay_maintenance || []
    changes = {
      relay_maintenance: item.enter
        ? [...held, item.address]
        : held.filter((a) => a !== item.address),
    }
    if (props.settings.relay_maintenance_revision)
      changes.relay_maintenance_revision = props.settings.relay_maintenance_revision
  } else {
    if (required.value !== (mode.value !== 'enable')) {
      error.value = '报到设置已更新，请关闭后重新操作。'
      return
    }
    const value = mode.value === 'disable' ? '' : password.value?.value || ''
    const size = new TextEncoder().encode(value).length
    if (isPassword.value && (!value.trim() || size < 6 || size > 72)) {
      error.value = errors.registration_password_length_6_to_72_bytes
      return
    }
    changes = { registration_password: value }
  }
  clear()
  const ok = await props.mutate('settings', 'PATCH', changes)
  if (ok) {
    await nextTick()
    if (mode.value === 'defaults') reset()
    modal.value?.close()
  } else {
    await nextTick()
    error.value =
      props.failure ||
      (mode.value === 'maintenance'
        ? '维护状态未能保存，请刷新后重试。'
        : mode.value === 'defaults'
          ? '未能保存，请检查网段和中继地址后重试。'
          : '报到设置未能保存，请重试。')
  }
}
</script>

<template>
  <div class="server-columns">
    <form class="section-box" @submit.prevent="open('defaults')">
      <h3><Network />新房间默认设置</h3>
      <p>已有房间的网段和中继保持不变。</p>
      <label
        >默认网段池
        <span class="input"
          ><input
            v-model="subnet"
            required
            pattern=".*\S.*"
            spellcheck="false"
            data-testid="settings-subnet"
            :disabled="busy"
            placeholder="私有 IPv4 网段"
        /></span>
      </label>
      <small>每个房间分配一个 /24 子网。</small>
      <div class="peer-title">
        <span>中继节点</span>
        <button
          type="button"
          class="text-btn"
          data-testid="settings-add-peer"
          :disabled="busy || peers.length >= 16"
          @click="peers.push('')"
        >
          <Plus />新增节点
        </button>
      </div>
      <div class="peer" v-for="(_, i) in peers" :key="i">
        <div class="input">
          <input
            v-model="peers[i]"
            pattern=".*\S.*"
            :aria-label="'中继地址 ' + (i + 1)"
            spellcheck="false"
            :disabled="busy"
            required
            placeholder="tcp://主机名:端口"
            data-testid="settings-peer"
          />
        </div>
        <button
          type="button"
          class="icon-btn"
          :disabled="busy || peers.length === 1"
          :aria-label="'删除中继节点 ' + (i + 1)"
          @click="peers.splice(i, 1)"
        >
          <Trash2 />
        </button>
      </div>
      <small
        >支持 TCP 和 UDP。{{
          settings.lab ? '隔离测试仅接受回环地址。' : '请填写已部署的中继地址。'
        }}</small
      >
      <template v-if="hasTransport">
        <div class="peer-title">
          <span id="relay-transport-title">仅用 TCP 连接中继</span>
          <button
            type="button"
            role="switch"
            class="switch"
            aria-labelledby="relay-transport-title"
            aria-describedby="relay-transport-help"
            :aria-checked="transport === 'tcp'"
            :disabled="busy"
            data-testid="settings-relay-transport"
            @click="transport = transport === 'tcp' ? 'dual' : 'tcp'"
          >
            <i />
          </button>
        </div>
        <small id="relay-transport-help">
          仅影响新房间，游戏仍可使用 UDP。每个中继都需提供同主机、同端口的 TCP 地址。
        </small>
      </template>
      <p v-if="conflict" role="alert">服务器配置已变更，请重新载入后再编辑。</p>
      <p v-else-if="duplicatePeers" role="alert">中继地址重复，请删除重复项或更换地址。</p>
      <div class="actions">
        <button
          v-if="dirty || conflict"
          type="button"
          class="outline"
          :disabled="busy"
          @click="reset"
        >
          {{ conflict ? '重新载入' : '撤销更改' }}
        </button>
        <button
          class="primary"
          data-testid="settings-save"
          :disabled="!dirty || conflict || duplicatePeers || busy"
        >
          保存设置
        </button>
      </div>
    </form>

    <div class="server-side">
      <section v-if="typeof required === 'boolean'" class="section-box">
        <div class="flex-title">
          <h3><KeyRound />报到密码</h3>
          <button
            role="switch"
            class="switch"
            :aria-checked="required"
            aria-label="报到密码"
            data-testid="settings-password-toggle"
            :disabled="busy"
            @click="open(required ? 'disable' : 'enable')"
          >
            <i />
          </button>
        </div>
        <p>
          {{
            required ? '新设备首次报到时需要输入密码。' : '新设备无需密码即可报到。'
          }}已注册设备和各房间的密码不受影响。
        </p>
        <button
          v-if="required"
          class="text-btn"
          data-testid="settings-password-change"
          :disabled="busy"
          @click="open('change')"
        >
          修改报到密码
        </button>
      </section>
      <section class="section-box">
        <h3><RadioTower />服务信息</h3>
        <dl>
          <div>
            <dt>主控版本</dt>
              <dd>{{ settings.hub_update?.version || '—' }}</dd>
            </div>
            <div v-if="settings.hub_update">
              <dt>主控自动更新</dt>
              <dd>{{ settings.hub_update.enabled ? '已开启' : '未开启' }} · {{ settings.hub_update.channel === 'preview' ? '候选版' : '稳定版' }}</dd>
            </div>
            <div>
              <dt>运行模式</dt>
            <dd>{{ settings.lab ? '隔离测试' : '常规' }}</dd>
          </div>
          <div>
            <dt>配置下发地址</dt>
            <dd data-testid="settings-config">{{ settings.config_server || '—' }}</dd>
          </div>
          <div>
            <dt>凭证有效期</dt>
            <dd>{{ settings.ttl_seconds }} 秒</dd>
          </div>
          <div>
            <dt>中继预留网络名</dt>
            <dd>{{ relay.pool_enabled ? '可用 ' + relay.available + ' 个' : '未启用' }}</dd>
          </div>
        </dl>
      </section>
    </div>
    <section v-if="relays.length" class="section-box relay-monitor">
      <h3><RadioTower />中继状态</h3>
      <p>根据运行中设备的近期上报统计。暂无观测不代表离线。维护仅影响新房间。</p>
      <small v-if="dirty || conflict">请先保存或撤销默认设置的更改，再调整维护状态。</small>
      <small v-else-if="available <= 1">{{ errors.relay_maintenance_exhausted }}</small>
      <div v-for="r in relays" :key="r.address" class="relay-row" data-testid="relay-row">
        <div>
          <strong>{{ r.address }}</strong>
          <small>
            {{ r.state === 'observed' ? '已观测' : '暂无观测'
            }}{{ r.maintenance ? ' · 维护中' : '' }}
          </small>
        </div>
        <div class="relay-numbers">
          <span
            >平均链路 RTT
            {{
              r.state === 'observed' && r.latency_ms != null
                ? +r.latency_ms.toFixed(2) + ' ms'
                : '—'
            }}</span
          >
          <span>观测连接 {{ r.connections }}</span>
          <span>房间引用 {{ r.rooms }}</span>
        </div>
        <button
          class="outline"
          data-testid="relay-maintenance"
          :disabled="busy || dirty || conflict || (!r.maintenance && available <= 1)"
          @click="changeMaintenance(r)"
        >
          {{ r.maintenance ? '退出维护' : '进入维护' }}
        </button>
      </div>
    </section>
  </div>

  <dialog
    ref="modal"
    aria-labelledby="settings-confirm-title"
    @close="clear"
    @cancel="busy && $event.preventDefault()"
  >
    <form class="dialog-body" @submit.prevent="confirm">
      <button
        class="icon-btn close"
        type="button"
        aria-label="关闭"
        :disabled="busy"
        @click="modal?.close()"
      >
        <X />
      </button>
      <h2 id="settings-confirm-title">{{ heading }}</h2>
      <template v-if="mode === 'defaults'">
        <p>以下变更只应用于今后创建的房间，不会修改中继服务器上的白名单。</p>
        <dl>
          <div v-if="patch.subnet_pool">
            <dt>新网段池</dt>
            <dd>{{ patch.subnet_pool }}</dd>
          </div>
          <div v-if="patch.peers">
            <dt>中继节点</dt>
            <dd>
              <span v-for="(peer, i) in patch.peers" :key="i">{{ peer }}</span>
            </dd>
          </div>
          <div v-if="patch.relay_transport">
            <dt>中继连接方式</dt>
            <dd>
              {{ patch.relay_transport === 'tcp' ? '仅用 TCP' : '按节点地址使用 TCP 或 UDP' }}
            </dd>
          </div>
        </dl>
        <p v-if="conflict" role="alert">服务器配置已变更，请返回并重新载入。</p>
      </template>
      <template v-else-if="mode === 'maintenance' && pending">
        <p class="relay-address">{{ pending.address }}</p>
        <p>
          {{ pending.enter ? '新房间将跳过该中继。' : '新房间可再次使用该中继。' }}同一地址和端口的
          TCP、UDP 同时生效，已有房间保持不变。
        </p>
        <p v-if="relayStale" role="alert">中继设置已变更，请返回重新选择。</p>
      </template>
      <p v-else-if="mode === 'disable'">
        关闭后，知道设备接入地址的任何人都可以报到。各房间的入房条件保持不变。
      </p>
      <template v-else>
        <p>{{ mode === 'change' ? '旧报到密码将立即失效。' : '' }}只有新设备首次报到需要此密码。</p>
        <label
          >新报到密码
          <span class="input"
            ><input
              ref="password"
              type="password"
              autocomplete="new-password"
              required
              data-testid="settings-password"
              placeholder="6 至 72 字节"
              :disabled="busy"
              @input="error = ''"
          /></span>
        </label>
        <small>保存后无法查看，请自行妥善保管。</small>
      </template>
      <p v-if="error" role="alert">{{ error }}</p>
      <div class="actions">
        <button type="button" class="outline" :disabled="busy" @click="modal?.close()">取消</button>
        <button
          class="primary"
          :class="{ destructive: mode === 'disable' }"
          data-testid="settings-confirm"
          :disabled="
            busy ||
            (mode === 'defaults' && (conflict || !dirty)) ||
            (mode === 'maintenance' && relayStale)
          "
        >
          {{
            mode === 'maintenance'
              ? '确认' + heading
              : mode === 'disable'
                ? '确认关闭'
                : mode === 'enable'
                  ? '确认开启'
                  : '确认保存'
          }}
        </button>
      </div>
    </form>
  </dialog>
</template>

<style scoped>
.server-columns {
  display: grid;
  grid-template-columns: minmax(0, 1.32fr) minmax(0, 1fr);
  align-items: start;
  gap: 18px;
}
.server-side {
  display: grid;
  gap: 18px;
  min-width: 0;
}
.section-box {
  padding: 22px 24px;
  border: 1px solid var(--hair);
  border-radius: 14px;
  min-width: 0;
}
.flex-title,
.peer-title,
.peer,
.actions,
h3,
dl div {
  display: flex;
  gap: 10px;
  align-items: center;
}
.flex-title,
.peer-title,
dl div {
  justify-content: space-between;
}
h3 {
  font-size: 15px;
}
h3 svg {
  color: var(--blue);
}
.section-box p {
  margin-top: 9px;
}
.input {
  height: 40px;
}
small {
  display: block;
  font-size: 12px;
  margin-top: 6px;
}
.text-btn {
  margin-top: 14px;
}
.peer-title {
  margin-top: 20px;
  font-size: 13px;
  font-weight: 500;
}
.peer-title .text-btn {
  margin: 0;
}
.peer {
  margin-top: 8px;
  gap: 6px;
}
.peer .input {
  margin: 0;
  flex: 1;
  min-width: 0;
}
.peer .icon-btn svg {
  width: 16px;
}
.peer .icon-btn:hover:enabled {
  background: #fff2f2;
  color: #c74646;
}
.actions {
  margin-top: 22px;
  justify-content: flex-end;
}
button:disabled {
  opacity: 0.5;
}
dl {
  margin: 18px 0 0;
}
dl div {
  align-items: baseline;
}
dl div + div {
  margin-top: 13px;
}
dt {
  flex: none;
}
dd {
  font-size: 13px;
  text-align: right;
  overflow-wrap: anywhere;
  user-select: text;
  line-height: 1.6;
}
dd span {
  display: block;
}
dl div:has([data-testid='settings-config']) {
  flex-wrap: wrap;
  gap: 4px 12px;
}
[data-testid='settings-config'] {
  text-align: left;
}
.primary.destructive {
  background: #c74646;
}
.relay-monitor {
  grid-column: 1 / -1;
}
.relay-row,
.relay-numbers {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px 18px;
  font-size: 13px;
}
.relay-row {
  margin-top: 16px;
  padding-top: 14px;
  border-top: 1px solid var(--hair);
}
.relay-row > div:first-child {
  flex: 1 1 175px;
}
.relay-row > div:first-child,
.relay-address {
  overflow-wrap: anywhere;
  user-select: text;
}
.relay-numbers {
  font-variant-numeric: tabular-nums;
}
.relay-row button {
  margin-left: auto;
}
@media (max-width: 880px) {
  .relay-numbers {
    order: 1;
    width: 100%;
  }
}
@media (max-width: 820px) {
  .server-columns,
  .server-side {
    gap: 12px;
  }
  .server-columns {
    grid-template-columns: minmax(0, 1.21fr) minmax(0, 1fr);
  }
  .section-box {
    padding: 18px 16px;
  }
  dl div {
    flex-wrap: wrap;
    gap: 3px 12px;
  }
}
@media (max-width: 640px) {
  .server-columns {
    grid-template-columns: minmax(0, 1fr);
  }
}
</style>
