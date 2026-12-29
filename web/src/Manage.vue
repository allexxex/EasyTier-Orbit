<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import {
  Search,
  ShieldCheck,
  RefreshCw,
  Settings2,
  Monitor,
  Ban,
  Undo2,
  Plus,
  Trash2,
  Check,
  LockKeyhole,
  Router,
  Network,
  Pencil,
  Server,
  ArrowDown,
} from '@lucide/vue'
import CertificatePanel from './CertificatePanel.vue'
import AdminPassword from './AdminPassword.vue'
import RelayInstaller from './RelayInstaller.vue'
import {
  ui,
  save,
  matches,
  memberships,
  open,
  nameOf,
  byRoom,
  refresh,
  pool,
  pending,
  assigned,
  show,
  demo,
  desktop,
} from './store'
import {
  stamp,
  label,
  symbol,
  errors,
  deviceOrigin,
  relayDraft,
  relayURLs,
  validRegistrationPassword,
  type Settings,
  type RelayObservation,
} from './model'
const q = ref(''),
  filter = ref('全部')
const rows = computed(() => {
  const list =
    filter.value === '待分配'
      ? pending.value
      : filter.value === '已分配'
        ? pool.value.filter((d) => assigned.value.has(d.id))
        : filter.value === '已拉黑'
          ? ui.devices.filter((d) => d.blocked)
          : ui.devices
  return list.filter((d) => matches(d, q.value))
})
const peers = ref<string[]>([]),
  subnet = ref(''),
  deviceURL = ref(''),
  transport = ref<Settings['relay_transport']>(),
  initial = ref('')
const quick = computed(() => !desktop && ui.settings?.quick_setup === true)
const draftPeers = computed(() => quick.value ? relayURLs(peers.value) : peers.value.map((p) => p.trim()))
const invalidDevice = computed(() => quick.value && !!deviceURL.value.trim() && !deviceOrigin(deviceURL.value))
const serverTransport = computed(() => {
  const mode = ui.settings?.relay_transport
  return mode === 'tcp' || mode === 'dual' ? mode : undefined
})
const local = (server?: Settings) => JSON.stringify(server
  ? [server.peers, server.subnet_pool, serverTransport.value, server.device_url || '', quick.value]
  : [draftPeers.value, subnet.value, transport.value, deviceURL.value, quick.value])
const dirty = computed(() => initial.value !== '' && initial.value !== local())
function reset() {
  if (!ui.settings) return
  peers.value = quick.value ? relayDraft(ui.settings.peers) : ui.settings.peers.slice()
  subnet.value = ui.settings.subnet_pool
  deviceURL.value = ui.settings.device_url || ''
  transport.value = serverTransport.value
  initial.value = local(ui.settings)
}
watch(
  () => ui.settings,
  () => {
    if (!dirty.value) reset()
  },
  { immediate: true }
)
const monitor = ref<HTMLElement>()
const deploying = ref('')
function goToRelays() {
  monitor.value?.scrollIntoView({ block: 'start' })
  monitor.value?.focus({ preventScroll: true })
}
function apply() {
  const settings = ui.settings
  if (ui.busy || invalidDevice.value) return
  if (!settings || initial.value !== local(settings)) {
    ui.error = '设置已在别处修改，请重新载入再保存'
    return
  }
  const urls = draftPeers.value
  const patch: Partial<Settings> = {}
  if (quick.value && deviceOrigin(deviceURL.value) !== (settings.device_url || ''))
    patch.device_url = deviceOrigin(deviceURL.value)
  if (urls.length !== settings.peers.length || urls.some((url, i) => url !== settings.peers[i].trim()))
    patch.peers = urls
  if (subnet.value.trim() !== settings.subnet_pool.trim()) patch.subnet_pool = subnet.value.trim()
  if (transport.value && serverTransport.value && transport.value !== serverTransport.value)
    patch.relay_transport = transport.value
  if (!Object.keys(patch).length) {
    reset()
    return
  }
  const firstRelay = quick.value && !settings.peers.length && urls.length > 0
  void save('settings', 'PATCH', patch, quick.value ? '设置已保存' : '默认设置已保存', () => {
    reset()
    if (firstRelay) goToRelays()
  })
}
const relays = computed(() =>
  Array.isArray(ui.settings?.relay_maintenance) && Array.isArray(ui.settings?.relay_status)
    ? ui.settings.relay_status
    : []
)
const available = computed(() => relays.value.filter((r) => !r.maintenance).length)
const canDeploy = computed(() => relays.value.length <= 8 && relays.value.every(
  (r) => /^\d+\.\d+\.\d+\.\d+:\d+$/.test(r.address) &&
    !/^(?:192\.0\.2|198\.51\.100|203\.0\.113)\./.test(r.address) &&
    ui.settings?.peers.includes('tcp://' + r.address)
))
watch([() => JSON.stringify(ui.settings?.peers), dirty], () => { deploying.value = '' })
const maintenance = ref<{ address: string; enter: boolean; revision: string }>()
const relayRevision = computed(() =>
  JSON.stringify([
    ui.settings?.peers,
    ui.settings?.relay_maintenance,
    ui.settings?.relay_maintenance_revision,
  ])
)
const relayStale = computed(() => {
  const item = maintenance.value
  return (
    !item ||
    item.revision !== relayRevision.value ||
    dirty.value ||
    !relays.value.some((r) => r.address === item.address && r.maintenance !== item.enter) ||
    (item.enter && available.value <= 1)
  )
})
function resetMaintenance() {
  maintenance.value = undefined
}
function changeMaintenance(r: RelayObservation) {
  if (ui.busy || dirty.value || (!r.maintenance && available.value <= 1)) return
  maintenance.value = { address: r.address, enter: !r.maintenance, revision: relayRevision.value }
}
function saveMaintenance() {
  const item = maintenance.value
  if (ui.busy || !item || relayStale.value) return
  const held = ui.settings?.relay_maintenance || []
  const relay_maintenance = item.enter ? [...held, item.address] : held.filter((a) => a !== item.address)
  const patch: Partial<Settings> = { relay_maintenance }
  if (ui.settings?.relay_maintenance_revision)
    patch.relay_maintenance_revision = ui.settings.relay_maintenance_revision
  void save(
    'settings',
    'PATCH',
    patch,
    item.enter ? '中继已进入维护' : '中继已退出维护',
    resetMaintenance
  )
}
watch(() => ui.page, resetMaintenance)
watch(relays, (rows) => {
  if (maintenance.value && !rows.some((r) => r.address === maintenance.value?.address)) resetMaintenance()
})
const registrationRequired = computed(() => ui.settings?.registration_password_required)
const registrationMode = ref<'' | 'enable' | 'change' | 'disable'>('')
const registrationInput = ref<HTMLInputElement | null>(null)
const registrationError = ref('')
function resetRegistration() {
  registrationMode.value = ''
  registrationError.value = ''
}
watch(registrationRequired, resetRegistration)
function saveRegistration() {
  const mode = registrationMode.value
  if (!mode || ui.busy || registrationRequired.value === undefined) return
  const password = mode === 'disable' ? '' : registrationInput.value?.value || ''
  if (mode !== 'disable' && !validRegistrationPassword(password)) {
    registrationError.value = errors.registration_password_length_6_to_72_bytes
    return
  }
  if (registrationInput.value) registrationInput.value.value = ''
  registrationError.value = ''
  const message =
    mode === 'disable' ? '报到密码已关闭' : mode === 'enable' ? '报到密码已开启' : '报到密码已更新'
  void save('settings', 'PATCH', { registration_password: password }, message, resetRegistration)
}
const actions: Record<string, string> = {
  'room.create': '创建房间',
  'room.update': '更新房间',
  'room.password': '更新加入方式或密码',
  'room.delete': '删除房间',
  'room.expired': '房间到期',
  'device.update': '更新设备',
  'device.register': '注册设备',
  'member.join': '自助加入',
  'member.remove': '移除成员',
  'member.toggle': '切换房间连接',
  'member.assign.member': '指派成员',
  'member.assign.owner': '指派房主',
  'member.assign.observer': '指派观察者',
  'settings.update': '更新全局设置',
  'admin.password': '修改管理员密码',
  'relay.export': '下载中继配置',
  'relay.issue': '生成中继接入码',
  'relay.claim': '领取中继配置',
  'credential.issued': '签发凭证',
  'credential.revoked': '撤销凭证',
}
const actor = (id: string) => (id === 'admin' ? '管理员' : id === 'system' ? '系统' : id === 'relay' ? '中继' : nameOf(id))
const target = (id: string) =>
  id
    .split('/')
    .map((k) => byRoom(k)?.name || nameOf(k))
    .join(' / ')
const logs = computed(() =>
  ui.logs.filter((l) =>
    [actor(l.actor), l.action, actions[l.action], l.target, target(l.target)]
      .join(' ')
      .toLowerCase()
      .includes(q.value.trim().toLowerCase())
  )
)
</script>
<template>
  <div class="toolbar subhead">
    <h1>{{ ui.page === 'devices' ? '设备管理' : ui.page === 'logs' ? '操作日志' : '全局设置' }}</h1>
    <span class="count" v-if="ui.page !== 'settings'">
      {{ ui.page === 'logs' ? logs.length : rows.length }}
    </span>
    <div class="spacer" />
    <label class="search" v-if="ui.page !== 'settings'">
      <Search />
      <input v-model="q" :placeholder="ui.page === 'logs' ? '搜索操作或目标' : '搜索设备'" />
    </label>
    <button class="btn" @click="refresh(true)">
      <RefreshCw />
      刷新
    </button>
  </div>
  <section v-if="ui.page === 'devices'" class="panel">
    <div class="tabs">
      <button
        v-for="t in ['全部', '待分配', '已分配', '已拉黑']"
        :class="{ chosen: t === filter }"
        @click="filter = t"
      >
        {{ t }}
      </button>
    </div>
    <div class="scroll">
      <table>
        <thead>
          <tr>
            <th>设备名称</th>
            <th>操作系统</th>
            <th>状态</th>
            <th>所属房间</th>
            <th>最近在线</th>
            <th>操作</th>
          </tr>
        </thead>
        <tbody>
          <tr v-for="d in rows" :key="d.id">
            <td>
              <button class="identity" @click="open('device', '', d.id)">
                <span class="tile"><component :is="symbol(d)" /></span>
                <div>
                  {{ label(d) }}
                  <ShieldCheck class="accent" v-if="d.admin" :size="14" />
                  <small>{{ d.hostname }}</small>
                </div>
              </button>
            </td>
            <td>{{ d.platform }}</td>
            <td>
              <span :class="d.blocked ? 'danger' : d.online ? 'accent' : ''">
                {{ d.blocked ? '已拉黑' : d.online ? '在线' : '离线' }}
              </span>
            </td>
            <td>
              <button v-for="r of memberships(d.id)" class="chip" @click="show(r.id)">{{ r.name }}</button>
              <small v-if="!assigned.has(d.id)">{{ d.blocked ? '—' : '待分配' }}</small>
            </td>
            <td>{{ stamp(d.last_seen) }}</td>
            <td>
              <div class="row">
                <button class="icon" @click="open('device', '', d.id)" title="设备设置"><Pencil /></button>
                <button class="icon" v-if="!d.blocked" @click="open('assign', '', d.id)" title="分配房间">
                  <Plus />
                </button>
                <button
                  class="icon"
                  @click="open('block', '', d.id)"
                  :title="d.blocked ? '解除拉黑' : '拉黑'"
                >
                  <component :is="d.blocked ? Undo2 : Ban" />
                </button>
              </div>
            </td>
          </tr>
        </tbody>
      </table>
    </div>
    <div class="empty" v-if="!rows.length">
      <Monitor />
      没有符合条件的设备
    </div>
  </section>
  <section v-else-if="ui.page === 'logs'" class="panel">
    <div class="scroll">
      <table>
        <thead>
          <tr>
            <th>操作时间</th>
            <th>操作者</th>
            <th>操作</th>
            <th>目标</th>
          </tr>
        </thead>
        <tbody>
          <tr v-for="l in logs" :key="l.id">
            <td>{{ stamp(l.at) }}</td>
            <td :title="l.actor">{{ actor(l.actor) }}</td>
            <td :title="l.action">{{ actions[l.action] || l.action }}</td>
            <td :title="l.target">{{ target(l.target) }}</td>
          </tr>
        </tbody>
      </table>
    </div>
    <p class="pad">{{ logs.length ? '显示最近 200 条记录中的匹配项' : '暂无匹配记录' }}</p>
  </section>
  <div v-else-if="ui.settings" class="settings">
    <form class="panel stack pad" @submit.prevent="apply">
      <h2>
        <Server v-if="quick" />
        <Settings2 v-else />
        {{ quick ? '设备接入与中继' : '新房间默认设置' }}
      </h2>
      <template v-if="quick">
        <label>
          设备接入地址
          <input
            v-model="deviceURL"
            type="url"
            placeholder="留空，跟随设备报到地址"
            spellcheck="false"
            autocomplete="off"
            :aria-invalid="invalidDevice"
          />
        </label>
        <small v-if="invalidDevice" class="danger" role="alert">{{ errors.invalid_device_url }}</small>
        <small v-else>
          用 IP 直连时建议留空，配置会从报到的 IP 和端口下发。固定入口请填设备的 HTTPS 外部地址，勿填管理地址。只影响新报到。
        </small>
      </template>
      <p v-else>保存后只用于新房间。已有房间保持原来的中继地址和网段。</p>
      <label v-if="!quick">
        默认网段池
        <input v-model="subnet" required placeholder="10.84.0.0/16" />
      </label>
      <small v-if="!quick">使用私有 IPv4 网段。每个房间占用一个 /24，自动跳过 10.84.126.0/24。</small>
      <div class="row">
        <h3>中继节点</h3>
        <div class="spacer" />
        <button type="button" class="btn" :disabled="draftPeers.length >= 16" @click="peers.push('')">
          <Plus />
          新增节点
        </button>
      </div>
      <div class="row" v-for="(_, i) in peers" :key="i">
        <input
          v-model="peers[i]"
          :aria-label="'中继地址 ' + (i + 1)"
          required
          :placeholder="quick ? '外部 IPv4:端口，如 192.0.2.10:32010' : 'tcp://127.0.0.1:11010'"
        />
        <button
          type="button"
          class="icon"
          :disabled="!quick && peers.length === 1"
          @click="peers.splice(i, 1)"
          title="删除节点"
        >
          <Trash2 />
        </button>
      </div>
      <template v-if="quick">
        <p v-if="!peers.length" class="setup-empty">尚未配置中继。添加节点并保存后，即可下载配置或生成接入码。</p>
        <small v-else>
          填写中继的外部 IPv4 和端口，自动配置 TCP 与 UDP。也可单独填写 tcp:// 或 udp:// 地址。
          节点调整后请更新各台中继配置，已有房间仍沿用原地址。
        </small>
        <label>
          默认网段池
          <input v-model="subnet" required placeholder="10.84.0.0/16" />
        </label>
        <small>每个新房间分配一个 /24，请避开现有局域网和 VPN 网段。</small>
      </template>
      <small v-else>
        支持 TCP 和 UDP。{{
          ui.settings.lab ? '实验模式仅接受回环地址。' : ''
        }}此处不会修改中继白名单或部署节点。
      </small>
      <div v-if="serverTransport && transport" class="row">
        <div class="spacer">
          <label for="relay-tcp">仅用 TCP 连接中继</label>
          <small id="relay-tcp-hint">
            仅影响新房间，游戏仍可使用 UDP。每个中继都需提供同主机、同端口的 TCP 地址。
          </small>
        </div>
        <button
          id="relay-tcp"
          type="button"
          role="switch"
          class="toggle"
          aria-describedby="relay-tcp-hint"
          :aria-checked="transport === 'tcp'"
          :disabled="ui.busy"
          @click="transport = transport === 'tcp' ? 'dual' : 'tcp'"
        >
          <i />
        </button>
      </div>
      <p v-if="ui.error && !ui.modal" class="danger" role="alert">{{ ui.error }}</p>
      <div class="row flow">
        <button class="btn primary" :disabled="!dirty || ui.busy || invalidDevice">
          <Check />
          保存设置
        </button>
        <button
          type="button"
          class="btn"
          @click="
            () => {
              reset()
              ui.error = ''
            }
          "
        >
          重新载入
        </button>
        <button v-if="quick && relays.length && !dirty" type="button" class="link" @click="goToRelays">
          查看部署 <ArrowDown />
        </button>
      </div>
    </form>
    <div class="stack">
      <CertificatePanel v-if="quick" />
      <AdminPassword v-if="quick" />
      <section v-if="quick && ui.settings?.hub_update" class="panel pad stack">
        <h2><Router />主控与 Web 自动更新</h2>
        <p>当前版本 {{ ui.settings.hub_update.version }} · {{ ui.settings.hub_update.enabled ? '已开启' : '未开启' }} · {{ ui.settings.hub_update.channel === 'preview' ? '公开测试候选版' : '稳定版' }}</p>
        <p v-if="ui.settings.hub_update.available">可用新版本 {{ ui.settings.hub_update.available }}</p>
        <p v-if="ui.settings.hub_update.result === 'failed'" class="danger">上次更新未成功，请在服务器查看更新服务日志；原服务不应因下载失败而被停止。</p>
        <small v-if="ui.settings.hub_update.checked_at">最近检查 {{ new Date(ui.settings.hub_update.checked_at * 1000).toLocaleString('zh-CN') }}</small>
        <small>每日服务器本地 04:15 后检查。启用须在主控服务器以 root 执行以下命令；Web 不具备 root 安装权限。</small>
        <code>python3 -IB /opt/et-orbit/current/orbitctl.py update-enable --apply</code>
      </section>
      <section v-if="typeof registrationRequired === 'boolean'" class="panel pad stack">
        <div class="row">
          <h2>
            <LockKeyhole />
            报到密码
          </h2>
          <div class="spacer" />
          <small>{{ registrationRequired ? '已开启' : '已关闭' }}</small>
          <button
            role="switch"
            aria-label="报到密码"
            :aria-checked="registrationRequired"
            class="toggle"
            :disabled="ui.busy || !!registrationMode"
            @click="registrationMode = registrationRequired ? 'disable' : 'enable'"
          >
            <i />
          </button>
        </div>
        <p>开启后，新设备首次报到时需要输入密码。已注册设备不受影响，入房密码仍由各房间单独设置。</p>
        <div v-if="registrationMode === 'disable'" class="stack" @keydown.esc="resetRegistration">
          <p class="danger">关闭后，知道接入地址的新设备无需密码即可报到。确定关闭吗？</p>
          <div class="row flow">
            <button class="btn destructive" :disabled="ui.busy" @click="saveRegistration">确认关闭</button>
            <button class="btn" :disabled="ui.busy" @click="resetRegistration">取消</button>
          </div>
        </div>
        <form
          v-else-if="registrationMode"
          class="stack"
          @submit.prevent="saveRegistration"
          @keydown.esc="resetRegistration"
        >
          <label>
            新报到密码
            <input
              ref="registrationInput"
              type="password"
              autocomplete="new-password"
              required
              :disabled="ui.busy"
              @input="registrationError = ''"
            />
          </label>
          <small>
            6 到 72 字节，保存后无法查看。{{ demo ? '离线演示只模拟开关，请使用临时密码。' : '' }}
          </small>
          <p v-if="registrationError" class="danger" role="alert">{{ registrationError }}</p>
          <div class="row flow">
            <button class="btn primary" :disabled="ui.busy">
              {{ registrationMode === 'enable' ? '开启报到密码' : '更新报到密码' }}
            </button>
            <button type="button" class="btn" :disabled="ui.busy" @click="resetRegistration">取消</button>
          </div>
        </form>
        <div v-else-if="registrationRequired" class="row">
          <button class="link" :disabled="ui.busy" @click="registrationMode = 'change'">
            <Pencil />
            修改报到密码
          </button>
        </div>
      </section>
      <section class="panel pad stack">
        <h2>
          <Router />
          服务信息
        </h2>
        <p>
          {{ demo ? '离线演示' : ui.settings.lab ? '本机隔离实验' : '管理服务' }} · 凭证有效期
          {{ ui.settings.ttl_seconds }} 秒
        </p>
        <div class="row" v-if="ui.settings.config_server || quick">
          <Network :size="16" />
          <span class="mono">{{ ui.settings.config_server || '下发跟随设备报到地址' }}</span>
        </div>
        <p v-if="ui.relay">
          {{
            ui.relay.pool_enabled ? '剩余 ' + ui.relay.available + ' 个预留网络名' : '未启用预留网络名池'
          }}
        </p>
      </section>
      <section class="panel pad stack">
        <h2>
          <ShieldCheck />
          管理员设备
        </h2>
        <p>管理设备可主动访问普通成员，仅向普通成员开放指定服务端口。</p>
        <label class="search">
          <Search />
          <input v-model="q" placeholder="查找设备" />
        </label>
        <div class="short-list">
          <div v-for="d of pool.filter((d) => matches(d, q))" :key="d.id" class="row">
            <span class="truncate">{{ label(d) }}</span>
            <div class="spacer" />
            <button
              role="switch"
              :aria-checked="d.admin"
              :aria-label="'管理权限 ' + label(d)"
              :disabled="!ui.owner"
              class="toggle"
              @click="open('grant', '', d.id)"
            >
              <i />
            </button>
          </div>
        </div>
      </section>
    </div>
    <section v-if="relays.length" ref="monitor" tabindex="-1" class="panel pad stack relay-monitor" @keydown.esc="resetMaintenance">
      <h2><Router />{{ quick ? '中继部署与状态' : '中继状态' }}</h2>
      <p v-if="quick && !canDeploy" class="danger">{{ errors.relay_profile_requires_ipv4_tcp }}</p>
      <p>根据运行中设备的近期上报统计。暂无观测不代表离线。维护仅影响新房间。</p>
      <small v-if="dirty">请先保存或重新载入设置，再操作节点。</small>
      <small v-else-if="available <= 1">{{ errors.relay_maintenance_exhausted }}</small>
      <div v-for="r in relays" :key="r.address" class="relay-entry" data-testid="relay-row">
        <div class="row flow">
          <div class="relay-name">
            <strong>{{ r.address }}</strong>
            <small
              >{{ r.state === 'observed' ? '已观测' : '暂无观测'
              }}{{ r.maintenance ? ' · 维护中' : '' }}</small
            >
          </div>
          <div class="relay-numbers">
            <span
              >平均链路 RTT
              {{
                r.state === 'observed' && r.latency_ms != null ? +r.latency_ms.toFixed(2) + ' ms' : '—'
              }}</span
            >
            <span>观测连接 {{ r.connections }}</span>
            <span>房间引用 {{ r.rooms }}</span>
          </div>
          <button
            v-if="quick && canDeploy"
            class="btn"
            :disabled="ui.busy || dirty || !!maintenance"
            :aria-expanded="deploying === r.address"
            @click="deploying = deploying === r.address ? '' : r.address"
          >
            <Server />
            {{ deploying === r.address ? '收起部署' : '部署中继' }}
          </button>
          <button
            class="btn"
            data-testid="relay-maintenance"
            :disabled="ui.busy || dirty || !!maintenance || !!deploying || (!r.maintenance && available <= 1)"
            @click="changeMaintenance(r)"
          >
            {{ r.maintenance ? '退出维护' : '进入维护' }}
          </button>
        </div>
        <RelayInstaller
          v-if="quick && canDeploy && deploying === r.address"
          :endpoint="r.address"
          @dismiss="deploying = ''"
        />
        <div v-if="maintenance?.address === r.address" class="stack relay-confirm">
          <p>
            {{ maintenance.enter ? '新房间将跳过该中继。' : '新房间可再次使用该中继。' }}同一地址和端口的
            TCP、UDP 同时生效，已有房间保持不变。
          </p>
          <p v-if="relayStale" class="danger" role="alert">中继设置已变更，请返回重新选择。</p>
          <p v-else-if="ui.error && !ui.modal" class="danger" role="alert">{{ ui.error }}</p>
          <div class="row flow">
            <button class="btn primary" :disabled="ui.busy || relayStale" @click="saveMaintenance">
              {{ maintenance.enter ? '确认进入维护' : '确认退出维护' }}
            </button>
            <button class="btn" :disabled="ui.busy" @click="resetMaintenance">取消</button>
          </div>
        </div>
      </div>
    </section>
  </div>
</template>

<style scoped>
.relay-monitor {
  grid-column: 1 / -1;
  min-width: 0;
  scroll-margin-top: 90px;
}
.setup-empty {
  padding: 14px;
  background: var(--sub);
  border-radius: 9px;
  font-size: 13px;
}
.relay-entry {
  border-top: 1px solid var(--line);
  padding-top: 16px;
}
.relay-name {
  flex: 1 1 180px;
  overflow-wrap: anywhere;
}
.relay-name small {
  display: block;
  margin-top: 4px;
}
.relay-numbers {
  display: flex;
  flex-wrap: wrap;
  gap: 8px 22px;
  font-size: 13px;
  font-variant-numeric: tabular-nums;
}
.relay-entry > .row > .relay-numbers + .btn {
  margin-left: auto;
}
.relay-confirm {
  margin-top: 16px;
}
@media (max-width: 1060px) {
  .relay-numbers {
    order: 1;
    width: 100%;
  }
}
</style>
