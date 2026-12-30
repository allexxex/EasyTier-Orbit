<script setup lang="ts">
import { computed, ref, reactive, nextTick, onMounted, onUnmounted } from 'vue'
import {
  Server as ServerIcon,
  Pencil,
  Trash2,
  Settings,
  X,
  Minus,
  Square,
  ArrowRight,
  ChevronRight,
  Plus,
  Globe2,
  Copy,
  Check,
  ShieldCheck,
  CircleAlert,
  CircleHelp,
  Users,
  Power,
  Signal,
  LoaderCircle,
  Monitor,
  Gamepad2,
  Trees,
  MountainSnow,
  Sunset,
  Building2,
  LockKeyhole,
  Network,
  UserRound,
  Eye,
  EyeOff,
  RefreshCw,
  Shield,
  LogOut,
  Activity,
  ArrowUpCircle,
  Cpu,
  Link2,
} from '@lucide/vue'
import logo from './orbit.svg'
import {
  type Room,
  type Snapshot,
  type Action,
  type Form,
  demo,
  win,
  on,
  lock,
  request,
  ipOrigin,
  reason,
  message,
  copy,
  startup,
  serviceMode,
  type ServiceMode,
} from './api'

import ServerList from './ServerList.vue'
import CertificatePanel from './CertificatePanel.vue'
import HealthPanel from './HealthPanel.vue'
import CorePanel from './CorePanel.vue'
import { useCore } from './core'
import { invitation } from './invites'
import { useTray } from './tray'
import { held, networkNotice } from './roomNetwork'
import UpdatePanel from './UpdatePanel.vue'
import { health, fault, statuses as healthLabels, version } from './health'
import { useUpdates } from './updates'
import Console from './admin/Console.vue'
import { profiles, server, title, connected, pausedRooms, reset, type Server, type Profile } from './servers'
type Dialog = 'profile' | 'remove' | 'servers' | 'join' | 'settings' | 'members' | 'admin' | 'help' | 'health' | 'updates' | 'core' | 'invite' | 'verify' | 'certificate' | ''
const exampleInfo =
  import.meta.env.MODE === 'showcase'
    ? {
        join: 'ORBIT1 至 ORBIT3 使用密码 orbit-demo，ORBIT4 仅需房间号。',
        help: '用 https://protected.example.test 体验密码报到，演示密码为 orbit-demo。ORBIT1 至 ORBIT3 房间密码同上，ORBIT4 仅需房间号。',
      }
    : null

const toast = ref('')
let toastTimer = 0,
  timer = 0,
  copyTimer = 0
const toastElement = ref<HTMLDivElement>()
function notify(text: string) {
  clearTimeout(toastTimer)
  toast.value = text
  void nextTick(() => toastElement.value?.showPopover?.())
  toastTimer = window.setTimeout(() => {
    toast.value = ''
  }, 2800)
}
const { servers, current: active, online, remember, validate, save } = profiles(notify)
const waiting = computed(() => servers.filter(s => s.resumePending && !s.pending))
const address = computed({
  get: () => active.value.address,
  set: (value) => (active.value.address = value),
})
const base = computed(() => (active.value.active ? active.value.device : ''))
const data = computed(() => active.value.data),
  stale = computed(() => active.value.stale)
const syncing = computed(() => active.value.syncing)
const wantPass = computed(() => active.value.wantPass),
  replaceInvalid = computed(() => active.value.replaceInvalid)
const busy = computed(() => active.value.pending)
const password = ref(''),
  code = ref(''),
  access = ref(''),
  dialog = ref<Dialog>('')
const problem = ref('')
const inviteInput = ref('')
const invite = computed(() => invitation(inviteInput.value))
const error = computed({
  get: () => (dialog.value ? problem.value : active.value.error),
  set: (value) => {
    if (dialog.value) problem.value = value
    else active.value.error = value
  },
})
const admin = ref(false)
const consolePanel = ref<InstanceType<typeof Console>>()
const inspectingAdmin = ref(false)
const ipAddress = computed(() => ipOrigin(address.value))
const draft = reactive<Profile>({ name: '', device: '', admin: '' })
const editing = ref<Server>()
const saving = ref(false)
const mode = ref<ServiceMode>()
const core = useCore()
const diagnostics = health(servers, active, mode, () => core.version)
const coreTitle = computed(() => core.version === 'custom' ? '自定义' : core.version || '未选择')
const coreLocked = computed(() => switching.value || servers.some(s => s.active || !!s.pending || s.syncing) || !!busy.value)
const fromSettings = ref(false)
const needsCore = computed(() => core.state === 'missing' || core.state === 'invalid')
const updates = useUpdates(() =>
  !coreLocked.value && !core.busy && !admin.value && !inspectingAdmin.value &&
  !saving.value && !dialog.value && !waiting.value.length && !code.value && !password.value
)
const modePrompt = ref(false)
const switching = ref(false)
const ipCopied = ref(''),
  selected = ref(''),
  auto = ref(false),
  autoBusy = ref(false),
  showPass = ref(false)
const passInput = ref<HTMLInputElement>(),
  modal = ref<HTMLDialogElement>(),
  focus = ref<HTMLInputElement>()
const rooms = computed(() => data.value?.rooms || [])
const running = computed(() => rooms.value.filter(isUp).length)
const current = computed(() => rooms.value.find((r) => r.room_id === selected.value))
const blocked = computed(() => data.value?.status === 'blocked')
const canJoin = computed(() => !!data.value && !blocked.value && !stale.value)

const host = computed(() => (active.value.device ? new URL(active.value.device).host : ''))
const conflicts = computed(() => {
  const activeNets = new Set(
    rooms.value
      .filter((r) => r.enabled && r.room_enabled && !held(r))
      .map((r) => r.virtual_ip.split('.').slice(0, 3).join('.')),
  )
  return servers
    .filter(
      (s) =>
        s !== active.value &&
        s.active && !s.stale &&
        s.data?.rooms.some(
          (r) =>
            r.enabled && r.room_enabled && !held(r) && activeNets.has(r.virtual_ip.split('.').slice(0, 3).join('.')),
        ),
    )
    .map(title)
})
const roles: Record<string, string> = { owner: '房主', member: '成员', observer: '观察者' }
const types: Record<string, string> = { game: '游戏房间', isolated: '隔离房间', admin: '管理房间' }
const statuses: Record<string, string> = {
  running: '已连接',
  offline: '离线',
  waiting: '等待下发',
  starting: '准备中',
  unknown: '同步中',
  ip_mismatch: '地址异常',
  ip_unassigned: '等待虚拟地址',
  network_conflict: '网络冲突，已暂停',
  network_unverified: '网络待核实，暂缓连接',
  network_pending: '等待网络检查',
  issuing: '正在授权',
  stopping: '断开中',
  disabled: '已关闭',
}
const icons: Record<string, typeof Trees> = {
  forest: Trees,
  city: Building2,
  alpine: MountainSnow,
  desert: Sunset,
}
const mark = (r: Room) =>
  r.type === 'admin' ? Shield : r.type === 'isolated' ? LockKeyhole : icons[r.cover] || Gamepad2
function label(r: Room) {
  if (!r.room_enabled) return '已暂停'
  if (!stale.value && r.legacy_paused && held(r))
    return r.status === 'network_conflict' ? '网络冲突，已关闭' : '网络待核实，已关闭'
  if (!r.enabled) return '已关闭'
  return stale.value ? '未知' : statuses[r.status] || '同步中'
}
const isUp = (r: Room) => !stale.value && r.status === 'running' && r.enabled && r.room_enabled
const delay = (r: Room) =>
  !isUp(r) || r.latency_ms == null ? '—' : (r.latency_ms < 1 ? '< 1' : Math.round(r.latency_ms)) + ' ms'

const unsub: (() => void)[] = []
function clearSecrets() {
  password.value = ''
  access.value = ''
  code.value = ''
  showPass.value = false
}

async function example() {
  if (import.meta.env.MODE !== 'showcase' || !demo || busy.value) return
  const play = 'https://play.example.test'
  const existing = servers.find((s) => s.device === play)
  if (existing) {
    pick(existing)
    if (!existing.active) await apply('register')
    return
  }
  const first = server({ name: '周末游戏', device: play, admin: 'https://admin.play.example.test' })
  const second = server({
    name: '朋友小队',
    device: 'https://team.example.test',
    admin: 'https://admin.team.example.test',
  })
  const third = server({ name: '家庭网络', device: 'https://home.example.test', admin: '' })
  for (const s of [first, second, third]) {
    try {
      validate(s)
      servers.push(s)
    } catch {
      continue
    }
  }
  if (!servers.includes(first)) return
  pick(first)
  await Promise.all([apply('register'), servers.includes(second) && run(second, 'register')])
}
function edit() {
  active.value.invitation = ''
  active.value.replaceInvalid = active.value.wantPass = false
  active.value.fault = null
  error.value = ''
  clearSecrets()
}
function close() {
  inviteInput.value = ''
  if (dialog.value === 'certificate' || dialog.value === 'verify') saving.value = false
  if (dialog.value === 'core' && !core.needed) {
    for (const s of new Set([...servers, active.value])) {
      if (s.fault === 'core' && [message('core_missing'), message('core_integrity')].includes(s.error)) {
        s.fault = null
        s.error = ''
      }
    }
  }
  modePrompt.value = false
  modal.value?.close()
  dialog.value = ''
  selected.value = problem.value = ''
  editing.value = undefined
  Object.assign(draft, { name: '', device: '', admin: '' })
  clearSecrets()
}
async function open(name: Dialog, id = '', item?: Server) {
  if (name === 'members' && stale.value) return
  if ((busy.value && name !== 'servers') || saving.value || (name === 'join' && !canJoin.value)) return
  if (name === 'core') {
    fromSettings.value = dialog.value === 'settings'
    if (!core.task) void core.perform('check')
  }
  close()
  if (name === 'admin' || name === 'profile' || name === 'remove') {
    editing.value = name === 'admin' ? active.value : item
    const s = editing.value
    if (s) Object.assign(draft, { name: s.name, device: s.device, admin: s.admin })
  }
  selected.value = id
  dialog.value = name
  if (name === 'join') {
    code.value = active.value.invitation
    active.value.invitation = ''
  }
  await nextTick()
  if (dialog.value !== name) return
  modal.value?.showModal()
  focus.value?.focus()
  if ((name === 'settings' || name === 'health') && !demo) {
    try {
      mode.value = await serviceMode()
      if (!mode.value.installed && name === 'settings') auto.value = await startup(null)
    } catch (e) {
      mode.value = undefined
      if (dialog.value === name) problem.value = message(e)
    }
  }
}
function lockAdmin() {
  if (admin.value) void lock().catch(() => notify('管理会话未能正常锁定，请退出应用。'))
  admin.value = false
}
function hide() {
  lockAdmin()
  close()
}
function pick(s: Server) {
  if (saving.value) return
  const management = admin.value && s !== active.value
  hide()
  toast.value = ''
  ipCopied.value = ''
  active.value = s
  admin.value = !!s.admin && (management || !s.device)
  save()
  if (s.active) void sync(s)
}
async function previewInvite(e: ClipboardEvent) {
  const text = e.clipboardData?.getData('text/plain') || ''
  if (!invitation(text)) return
  e.preventDefault()
  await open('invite')
  if (dialog.value === 'invite') inviteInput.value = text.trim()
}
async function acceptInvite() {
  const link = invite.value
  if (!link || saving.value || busy.value) return
  const existing = servers.find(s => s.device === link.device)
  if (existing?.pending) { problem.value = '服务器正在处理请求，请稍后重试。'; return }
  if (!existing) {
    try { validate({name:'',device:link.device,admin:''}) }
    catch (e) { problem.value = message(e); return }
  }
  const s = existing ?? server()
  s.address = link.device
  pick(s)
  if (admin.value) lockAdmin()
  if (s.data?.status === 'blocked') { notify('设备已受限，请联系管理员'); return }
  s.invitation = link.code
  if (canJoin.value) await open('join')
  else if (s.active) notify('请等待连接恢复后再加入房间')
  else notify('请核对地址并连接，报到后将填入房间号')
}
useTray(servers, active, (s) => {
  if (!saving.value && !switching.value && !busy.value) pick(s)
}, async (s) => {
  if (saving.value || switching.value || s.pending || !s.active) return
  await run(s,'disconnect')
  if (s.active) notify(s.error || '断开失败，请打开服务器设置重试')
})
function toggleAdmin() {
  if (admin.value) lockAdmin()
  else if (active.value.admin) {
    close()
    admin.value = true
  }
}
function reviewCertificate(base: string, management: boolean, verify = false) {
  if (!base || saving.value || busy.value) return
  inspectingAdmin.value = management
  void open(verify ? 'verify' : 'certificate', base)
}
function trusted() {
  const endpoint = selected.value
  close()
  if (inspectingAdmin.value) {
    if (active.value.admin === endpoint) consolePanel.value?.checked()
  } else if (!admin.value && ipAddress.value === endpoint) void apply('register')
}
function forgotten() {
  const endpoint = selected.value
  close()
  if (inspectingAdmin.value) {
    if (active.value.admin === endpoint) consolePanel.value?.revoked()
  } else {
    for (const s of new Set([...servers, active.value])) {
      if ((s.device || ipOrigin(s.address)) === endpoint) reset(s)
    }
    save()
  }
  notify('已移除此地址的证书信任')
}
async function saveProfile() {
  if (saving.value || editing.value?.pending) return
  const s = editing.value
  const linkAdmin = dialog.value === 'admin'
  try {
    const next = validate(draft, s)
    if (s?.active && next.device !== s.device) throw Error('disconnect_first')
    const target = s || server()
    if (target.device !== next.device) reset(target)
    Object.assign(target, next, { address: next.device })
    if (!servers.includes(target)) servers.push(target)
    lockAdmin()
    pick(target)
    if ((linkAdmin && next.admin) || !next.device) admin.value = true
    else if (!s) await apply('register')
    else notify('已保存服务器')
  } catch (e) {
    error.value = message(e)
  }
}
async function stopProfile() {
  const s = editing.value
  if (!s || s.pending || saving.value) return
  if (s.resumePending) {
    reset(s)
    save()
    close()
    notify('已取消此服务器的自动恢复')
    return
  }
  if (!s.active) return
  saving.value = true
  try {
    await run(s, 'disconnect')
    if (!s.active) {
      close()
      notify('已断开「' + title(s) + '」')
    } else problem.value ||= s.error
  } finally {
    saving.value = false
  }
}
async function removeServer() {
  const s = editing.value
  if (!s || saving.value || s.pending) return
  saving.value = true
  try {
    if (s.active) {
      s.ticket++
      await request(s.device, 'disconnect')
    }
    reset(s)
    const index = servers.indexOf(s)
    if (index >= 0) servers.splice(index, 1)
    if (active.value === s) {
      hide()
      active.value = servers[Math.max(index - 1, 0)] || server()
    }
    close()
    save()
    notify('已从列表移除')
  } catch (e) {
    s.syncing = false
    error.value = message(e)
  } finally {
    saving.value = false
  }
}
function forgetAll() {
  for (const s of servers) reset(s)
  reset(active.value)
  hide()
  save()
}
function accept(s: Server, next: Snapshot) {
  const prev = s.data
  const visible = s === active.value && !admin.value
  if (prev && visible) {
    const removed = prev.rooms.find((r) => !next.rooms.some((n) => n.room_id === r.room_id))
    const updated = next.rooms.find((r) =>
      prev.rooms.some((n) => n.room_id === r.room_id && n.config_version !== r.config_version),
    )
    if (next.status === 'blocked') toast.value = ''
    else if (removed) notify('已移出「' + removed.name + '」')
    else if (next.rooms.length > prev.rooms.length) notify('已加入新房间')
    else if (updated) notify('「' + updated.name + '」配置已更新')
  }
  s.data = next
  s.fault = null
  s.stale = false
  if (
    visible &&
    ((dialog.value === 'members' && !current.value) || (blocked.value && dialog.value === 'join'))
  )
    close()
}
const permanent = [
  'certificate_untrusted',
  'certificate_changed',
  'certificate_expired',
  'certificate_storage',
  'config_origin_mismatch',
  'unauthorized',
  'wrong_device_server',
  'credential_store',
  'invalid_response',
  'core_missing',
  'core_integrity',
  'core_start',
  'core_admin_required',
  'ip_gateway',
  'not_connected',
]
async function run(s: Server, action: Action, form: Form = {}, id = '', background = false) {
  if (s.pending || (background && (s.syncing || !s.active))) return
  const visible = () => s === active.value && !admin.value
  const ticket = ++s.ticket
  if (background) s.syncing = true
  else {
    s.pending = id || action
    s.error = problem.value = ''
  }
  let dest = s.device
  let verify = false
  try {
    if (action === 'register' && !dest) {
      dest = validate({ name: s.name, device: s.address, admin: s.admin }, s).device
      if (!dest) throw Error('invalid_server')
    }
    if (!dest) throw Error('invalid_server')
    const next = await request(dest, action, form)
    if (ticket !== s.ticket) return
    if (!next) {
      reset(s)
      if (visible() && !background) close()
      save()
      return
    }
    const changed = !s.active || s.device !== dest
    s.device = s.address = dest
    if (!servers.includes(s)) servers.push(s)
    s.active = true
    s.resumePending = false
    s.wantPass = s.replaceInvalid = false
    accept(s, next)
    if (changed) save()
    if (visible() && !background && action !== 'toggle') close()
  } catch (e) {
    if (ticket !== s.ticket) return
    const key = reason(e)
    core.failed(key)
    const issue = fault(key)
    if (action === 'register' && key === 'certificate_untrusted' && ipOrigin(dest)) {
      s.wantPass = s.replaceInvalid = false
      verify = true
    } else if (
      action === 'register' &&
      ['registration_password_required', 'invalid_registration_password'].includes(key)
    ) {
      s.wantPass = true
      if (key === 'invalid_registration_password') s.error = message(e)
      if (visible()) void nextTick(() => passInput.value?.focus())
    } else if (permanent.includes(key)) {
      if (key !== 'unauthorized' && dest && s.active) {
        try {
          await request(dest, 'disconnect')
        } catch {}
        if (ticket !== s.ticket) return
      }
      reset(s)
      s.replaceInvalid = key === 'unauthorized'
      s.error = message(e)
      if (visible() && (dialog.value === 'join' || dialog.value === 'members')) close()
      save()
    } else if (
      s.active &&
      (background || ['offline', 'server_error'].includes(key)) &&
      action !== 'disconnect'
    ) {
      s.stale = true
      if (visible() && (dialog.value === 'join' || dialog.value === 'members')) close()
    } else if (visible() && dialog.value) problem.value = message(e)
    else s.error = message(e)
    if (issue && !verify) s.fault = issue
  } finally {
    if (ticket === s.ticket) {
      s.pending = ''
      s.syncing = false
      if (verify && visible() && !dialog.value && ipAddress.value === dest && !document.hidden)
        reviewCertificate(dest, false, true)
    }
  }
}
async function apply(action: Action, form: Form = {}, id = '') {
  const s = active.value
  if (s.pending || ((action === 'join' || action === 'toggle') && !canJoin.value)) return
  if (action === 'register') {
    if (needsCore.value) return open('core')
    if (!s.address.trim() || (s.wantPass && !access.value)) return
    if (s.wantPass) form.registration_password = access.value
    if (s.replaceInvalid) form.replace_invalid = true
  }
  access.value = password.value = ''
  showPass.value = false
  await run(s, action, form, id)
  if (action === 'register' && active.value === s && !dialog.value && s.invitation && canJoin.value)
    await open('join')
}
async function sync(s: Server = active.value) {
  await run(s, s.data ? 'refresh' : 'resume', {}, '', true)
}
function syncAll() {
  if (switching.value) return
  for (const s of servers) void sync(s)
}
async function refreshHealth() {
  syncAll()
  if (demo) return
  try { mode.value = await serviceMode() }
  catch { mode.value = undefined }
}
async function changeService(enabled: boolean) {
  if (switching.value || !mode.value?.installed) return
  switching.value = true
  problem.value = ''
  try {
    mode.value = await serviceMode(enabled)
    notify(enabled ? '后台服务已启动' : '已切回客户端运行')
  } catch (e) {
    problem.value = message(e)
    try {
      mode.value = await serviceMode()
    } catch {
      /* keep the error visible */
    }
  } finally {
    switching.value = modePrompt.value = false
    syncAll()
  }
}
async function copyIp(ip: string) {
  try {
    await copy(ip)
    ipCopied.value = ip
    clearTimeout(copyTimer)
    copyTimer = window.setTimeout(() => (ipCopied.value = ''), 1500)
    notify('已复制虚拟 IP')
  } catch {
    notify('复制失败，可选中地址手动复制')
  }
}
async function toggleStart() {
  if (demo || autoBusy.value) return
  autoBusy.value = true
  try {
    auto.value = await startup(!auto.value)
  } catch {
    notify('无法更改开机启动设置')
  } finally {
    autoBusy.value = false
  }
}

function toggleRemember() {
  remember.value = !remember.value
  if (!remember.value) for (const s of waiting.value) s.resumePending = false
  save()
}
function resumeSaved() {
  if (!remember.value || core.needed || core.task || switching.value || saving.value) return
  close()
  for (const s of waiting.value) {
    s.active = true
    s.resumePending = false
    void run(s, 'resume')
  }
}
function privateOnHide() {
  if (document.hidden && !demo) hide()
  else if (!document.hidden) syncAll()
}
onMounted(async () => {
  if (!demo) {
    const startupCore = core.perform('check')
    unsub.push(await on('tray-disconnect', forgetAll), await on('private-lock', hide))
    unsub.push(await on('core-changed', async () => {
      await core.perform('check')
      if (core.lastRollback) notify('内核启动或校验失败，已自动回退')
    }))
    document.addEventListener('visibilitychange', privateOnHide)
    try {
      mode.value = await serviceMode()
      if (mode.value.enabled) {
        for (const s of servers) s.active = mode.value.origins.includes(s.device)
      }
    } catch (e) {
      notify(message(e))
    }
    await startupCore
    core.startChecks(!!mode.value?.installed)
    if (active.value.admin && !active.value.device) admin.value = true
    // A freshly extracted portable copy can share the previous version's
    // profile. Don't dispatch resume/disconnect or rewrite the saved profile
    // while the new folder is still missing its runtime.
    for (const s of servers) {
      if (!s.active) continue
      if (core.needed && !mode.value?.enabled) {
        s.resumePending = true
        s.active = false
      }
      else void run(s, 'resume')
    }
  } else if (location.hash === '#rooms' || location.hash === '#admin') {
    await example()
    if (location.hash === '#admin') {
      admin.value = true
    }
  }
  timer = window.setInterval(syncAll, 4000)
})
onUnmounted(() => {
  hide()
  unsub.forEach((f) => f())
  document.removeEventListener('visibilitychange', privateOnHide)
  for (const t of [toastTimer, timer, copyTimer]) clearTimeout(t)
})
</script>

<template>
  <div class="app" :class="{ demo, configured: active.admin }">
    <header class="titlebar" data-tauri-drag-region>
      <div class="brand" data-tauri-drag-region>
        <img :src="logo" alt="" /><span>EasyTier Orbit</span>
        <button v-if="demo" class="demo-tag" @click="open('help')">交互演示</button>
      </div>

      <nav v-if="active.admin" class="mode" aria-label="工作区">
        <button data-testid="rooms-tab" :aria-current="!admin ? 'page' : undefined" @click="lockAdmin">
          <Gamepad2 />我的房间
        </button>
        <button
          data-testid="admin-tab"
          :aria-current="admin ? 'page' : undefined"
          @click="!admin && toggleAdmin()"
        >
          <ShieldCheck />管理控制台
        </button>
      </nav>
      <div class="controls">
        <button class="icon-btn" data-testid="invite-open" title="使用邀请链接" aria-label="使用邀请链接"
          :disabled="!!busy" @click="open('invite')"><Link2 /></button>
        <button
          v-if="!servers.length"
          class="host"
          data-testid="first-add"
          :disabled="!!busy"
          @click="open('profile')"
        >
          <Plus />添加服务器
        </button>
        <button
          v-if="servers.length"
          class="host switcher"
          data-testid="switch-server"
          @click="open('servers')"
          :title="title(active)"
        >
          <span class="dot" :class="{ ok: connected(active) && !pausedRooms(active), pendingDot: pausedRooms(active) }" /><span>{{ title(active) }}</span
          ><ChevronRight />
        </button>
        <button
          class="icon-btn"
          data-testid="settings"
          @click="open('settings')"
          aria-label="设置"
          title="设置"
          :disabled="!!busy"
        >
          <Settings />
        </button>
        <div v-if="!demo" class="wins">
          <button aria-label="最小化" @click="win('min')"><Minus /></button>
          <button aria-label="最大化或还原" @click="win('max')"><Square /></button>
          <button title="最小化到托盘" aria-label="隐藏到托盘" class="hide" @click="win('close')">
            <X />
          </button>
        </div>
      </div>
    </header>

    <div class="layout" :class="{ split: servers.length }">
      <ServerList
        v-if="servers.length"
        class="rail"
        :servers="servers"
        :active="active"
        :disabled="!!busy || saving"
        @pick="pick"
        @edit="open('profile', '', $event)"
        @add="open('profile')"
      />
      <Console
        v-if="admin && active.admin"
        ref="consolePanel"
        :key="active.admin"
        :base="active.admin"
        :device="active.device"
        :name="title(active)"
        @notify="notify"
        @edit="open('admin')"
        @verify="reviewCertificate(active.admin, true, true)"
        @lock="lockAdmin"
        @changed="sync(active)"
      />
      <template v-else>
        <main class="screen" v-if="!data">
          <div v-if="stale || busy === 'resume'" class="empty">
            <LoaderCircle class="spin" />
            <h1>正在恢复连接</h1>
            <p>{{ host }}</p>
            <button class="outline" @click="apply('disconnect')" :disabled="!!busy">断开连接</button>
          </div>
          <form v-else @submit.prevent="apply('register')" class="connect">
            <div class="form-emblem"><Network /></div>
            <h1>{{ wantPass ? '验证报到密码' : '连接服务器' }}</h1>
            <p>{{ wantPass ? '这台设备首次报到需要密码。' : '使用管理员提供的设备接入地址。' }}</p>
            <label
              >设备接入地址
              <span class="input"
                ><Globe2 /><input
                  data-testid="address"
                  @paste="previewInvite"
                  v-model="address"
                  @input="edit"
                  :readonly="!!active.device"
                  placeholder="IP:端口、HTTPS 地址或邀请链接"
                  :disabled="!!busy"
                  spellcheck="false"
                  autocomplete="off"
                  required /><button
                  v-if="ipAddress && !servers.some(s => s.admin === ipAddress)"
                  type="button"
                  title="查看设备证书"
                  aria-label="查看设备证书"
                  data-testid="device-certificate"
                  class="icon-btn"
                  :disabled="!!busy"
                  @click="reviewCertificate(ipAddress, false)"
                >
                  <ShieldCheck /></button
                ><button
                  v-if="active.device"
                  type="button"
                  aria-label="修改服务器"
                  class="icon-btn"
                  :disabled="!!busy"
                  @click="open('profile', '', active)"
                >
                  <Pencil /></button
              ></span>
            </label>
            <label v-if="wantPass"
              >报到密码
              <span class="input"
                ><LockKeyhole /><input
                  ref="passInput"
                  data-testid="registration"
                  :type="showPass ? 'text' : 'password'"
                  v-model="access"
                  @input="error = ''"
                  placeholder="输入报到密码"
                  :disabled="!!busy"
                  autocomplete="off"
                  required />
                <button
                  type="button"
                  class="icon-btn"
                  @click="showPass = !showPass"
                  :aria-label="showPass ? '隐藏密码' : '显示密码'"
                >
                  <EyeOff v-if="showPass" /><Eye v-else /></button
              ></span>
            </label>
            <p role="alert" v-if="error && !dialog"><CircleAlert />{{ error }}</p>
            <button v-if="needsCore" data-testid="core-setup" type="button"
              class="primary wide" :disabled="!!busy" @click="open('core')">
              <Cpu />{{ core.state === 'missing' && !mode?.installed ? '导入 EasyTier 内核' : '检查 EasyTier 内核' }}
            </button>
            <button
              v-else
              data-testid="connect"
              class="primary wide"
              :disabled="!!busy || core.task === 'check' || !address.trim() || (wantPass && !access)"
            >
              <LoaderCircle v-if="busy || core.task === 'check'" class="spin" />{{
                busy ? '连接中' : core.task === 'check' ? '正在检查内核' :
                wantPass ? '确认报到' : replaceInvalid ? '重新报到' : '连接服务器'
              }}<ArrowRight v-if="!busy && !core.task" />
            </button>
            <p v-if="needsCore" class="runtime-hint">设备报到需要内核。仅管理服务器可从右上角添加管理地址。</p>
            <button
              v-if="demo && !wantPass && !servers.length"
              type="button"
              class="text-btn"
              @click="example"
            >
              体验示例房间<ChevronRight />
            </button>
          </form>
        </main>
        <main v-else-if="blocked" class="screen">
          <div class="empty">
            <Shield />
            <h1>设备访问受限</h1>
            <p>请联系管理员确认设备权限。</p>
            <button class="outline" :disabled="!!busy" @click="apply('disconnect')">断开连接</button>
          </div>
        </main>
        <main v-else class="workspace">
          <div class="page">
            <div class="page-head">
              <div class="headline">
                <h1>我的房间</h1>
                <span v-if="rooms.length" class="count">{{ rooms.length }}</span>
              </div>
              <button
                v-if="canJoin && rooms.length"
                class="primary"
                :disabled="!!busy"
                data-testid="join-open"
                @click="open('join')"
              >
                <Plus />加入房间
              </button>
            </div>
            <p class="sync" v-if="!stale && conflicts.length">
              <CircleAlert />与{{
                conflicts.join('、')
              }}的房间网段重叠，可能影响通信。请停用冲突房间，或联系管理员更换网段。
            </p>
            <p v-if="stale" class="sync"><LoaderCircle class="spin" />{{ active.fault ? healthLabels[active.fault][0] : '连接中断' }}，正在重新连接…</p>
            <p role="alert" v-else-if="error && !dialog"><CircleAlert />{{ error }}</p>
            <section v-if="!rooms.length" class="empty pending">
              <div class="form-emblem"><Check /></div>
              <h2>报到成功</h2>
              <p>等待管理员分配房间，或使用房间号加入。</p>
              <button v-if="canJoin" class="primary" data-testid="join-open" @click="open('join')">
                <Plus />用房间号加入
              </button>
            </section>
            <section v-else class="rooms" aria-label="房间列表">
              <div class="row labels">
                <span>房间名称</span><span>虚拟 IP</span><span>在线成员</span><span>链路 RTT</span
                ><span>连接</span><span />
              </div>
              <article class="row entry" data-testid="room" v-for="room in rooms" :key="room.room_id"
                :class="{ held: !stale && held(room) }">
                <button
                  data-testid="detail"
                  class="identity"
                  :title="'查看 ' + room.name"
                  @click="open('members', room.room_id)"
                >
                  <span class="tile" :class="room.cover"><component :is="mark(room)" /></span>
                  <span class="room-name"
                    ><strong>{{ room.name }}</strong
                    ><small :class="{ active: isUp(room) }"
                      ><span class="dot" />{{ label(room) }}</small
                    ></span
                  >
                </button>
                <button
                  class="ip"
                  @click="copyIp(room.virtual_ip)"
                  :title="'复制 ' + room.virtual_ip"
                  :aria-label="'复制虚拟 IP ' + room.virtual_ip"
                >
                  {{ room.virtual_ip }}<Check v-if="ipCopied === room.virtual_ip" /><Copy v-else />
                </button>
                <button
                  class="metric"
                  @click="open('members', room.room_id)"
                  :title="'查看成员 · ' + room.name"
                >
                  <Users />{{ stale || held(room) ? '—' : room.online_members }}
                </button>
                <span class="metric latency" :title="isUp(room) ? '最佳活动链路的平均往返延迟，不代表游戏延迟' : '暂无延迟数据'"
                  ><Signal
                    v-if="isUp(room) && room.latency_ms !== null"
                    :class="{ slow: room.latency_ms >= 100 }"
                  />{{ delay(room) }}</span
                >
                <button
                  class="switch"
                  role="switch"
                  :aria-checked="room.enabled"
                  :aria-label="room.name + ' 的连接'"
                  :title="!stale && held(room) ? (room.legacy_paused ? '请在问题解决后手动开启连接' : '此房间已启用，当前连接暂停。关闭后将停止自动重试。') : undefined"
                  :disabled="!!busy || stale || !room.room_enabled"
                  @click="
                    apply('toggle', { room_id: room.room_id, enabled: !room.enabled }, room.room_id)
                  "
                >
                  <LoaderCircle v-if="busy === room.room_id" class="spin" /><i v-else />
                </button>
                <button
                  class="icon-btn arrow"
                  @click="open('members', room.room_id)"
                  :aria-label="room.name + ' 详情'"
                >
                  <ChevronRight />
                </button>
                <p v-if="!stale && held(room)" class="network-notice" role="status" data-testid="network-notice">
                  <CircleAlert aria-hidden="true" />{{ networkNotice(room) }}
                </p>
              </article>
            </section>
            <div v-if="rooms.length" class="summary">
              <span v-if="!stale">{{ running }} 个房间已连接</span><span v-else>正在恢复连接</span>
              <button @click="sync()" :disabled="syncing || !!busy" title="刷新房间">
                <RefreshCw :class="{ spin: syncing }" />刷新
              </button>
            </div>
          </div>
        </main>
      </template>
    </div>
    <footer>
      <span v-if="servers.length" class="footer-count">
        <span class="dot" :class="{ ok: online > 0 }" />{{ online }} / {{ servers.length }} 台已连接
        <span class="foot-address" :title="admin ? active.admin : active.device">{{
          admin ? active.admin : host
        }}</span>
      </span>
      <span v-else
        ><span class="dot" :class="{ pendingDot: busy || stale }" />{{
          stale || busy ? '连接中' : '未连接'
        }}</span
      >
      <span v-if="data && !admin"><Monitor />{{ data.hostname }}</span>
      <button v-else class="version" data-testid="core-footer" :disabled="!!busy" @click="open('core')">
        EasyTier Core {{ coreTitle }} · {{ core.lastRollback ? '已回退' : core.updateAvailable ? '有新版' : core.label }}
      </button>
    </footer>
    <dialog
      ref="modal"
      @cancel.prevent="!saving && close()"
      @click.self="!saving && close()"
      :class="{ panel: dialog === 'members', 'settings-dialog':dialog === 'settings' }"
    >
      <section v-if="dialog" class="dialog-body">
        <button class="icon-btn close" aria-label="关闭" :disabled="saving" @click="close"><X /></button>
        <CertificatePanel v-if="dialog === 'certificate' || dialog === 'verify'"
          :base="selected" :admin="inspectingAdmin" :verify="dialog === 'verify'"
          @close="close" @trusted="trusted" @forgotten="forgotten" @saving="saving = $event" />
        <form v-if="dialog === 'invite'" @submit.prevent="acceptInvite">
          <h2>使用邀请链接</h2>
          <label>邀请链接<span class="input"><Link2 /><input ref="focus" data-testid="invite-input"
            v-model="inviteInput" @input="problem=''" autocomplete="off" spellcheck="false" maxlength="1050"
            placeholder="https://…/invite#XXXXXX" /></span></label>
          <p v-if="invite" class="hint" data-testid="invite-preview">设备接入地址<br/><strong>{{invite.device}}</strong>
            <br/>{{ servers.some(s=>s.device===invite?.device && connected(s)) ? '已保存此服务器，请核对地址。' : '先连接并报到，再确认加入房间。' }}</p>
          <p v-else-if="inviteInput" role="alert">邀请链接无效，请粘贴完整的 HTTPS 邀请链接。</p>
          <p v-else class="hint">请核对发送人和服务器地址。链接不包含密码，确认后不会自动入房。</p>
          <p v-if="problem" role="alert">{{problem}}</p>
          <button class="primary wide" :disabled="!invite || !!busy" data-testid="invite-confirm">确认使用此服务器</button>
        </form>
        <form
          v-if="dialog === 'join' && canJoin"
          @submit.prevent="apply('join', { room_code: code.toUpperCase(), password })"
        >
          <h2>加入房间</h2>
          <label
            >房间号<span class="input"
              ><input
                ref="focus"
                data-testid="code"
                  @paste="previewInvite"
                v-model="code"
                minlength="6"
                maxlength="6"
                required
                class="code"
                pattern="[a-zA-Z0-9]{6}"
                @input="error = ''"
                placeholder="6 位数字或字母"
                spellcheck="false"
                autocomplete="off" /></span
          ></label>
          <label
            >房间密码<span class="input"
              ><input
                data-testid="password"
                type="password"
                v-model="password"
                autocomplete="off"
                @input="error = ''"
                placeholder="按房主要求填写，免密房间留空" /></span
          ></label>
          <p class="hint" v-if="demo">{{ exampleInfo?.join }}</p>
          <p v-if="error" role="alert">{{ error }}</p>
          <button
            class="primary wide"
            data-testid="join-submit"
            :disabled="!!busy || code.length !== 6"
          >
            {{ busy ? '加入中…' : '加入房间' }}
          </button>
        </form>
        <section v-if="dialog === 'members' && current" data-testid="members">
          <div class="panel-header">
            <span class="tile" :class="current.cover"><component :is="mark(current)" /></span>
            <div>
              <h2>{{ current.name }}</h2>
              <p>{{ types[current.type] }} · {{ roles[current.role] }}</p>
            </div>
          </div>
          <dl>
            <div>
              <dt>连接状态</dt>
              <dd :class="{ active: isUp(current), held: !stale && held(current) }">{{ label(current) }}</dd>
            </div>
            <div>
              <dt>我的虚拟 IP</dt>
              <dd>
                <button class="ip" @click="copyIp(current.virtual_ip)">
                  {{ current.virtual_ip }}<Copy />
                </button>
              </dd>
            </div>
            <div>
              <dt title="各活动连接中最低的平均往返延迟">最佳链路 RTT</dt>
              <dd>{{ delay(current) }}</dd>
            </div>
          </dl>
          <p v-if="!stale && held(current)" class="network-notice" role="status">
            <CircleAlert aria-hidden="true" />{{ networkNotice(current) }}
          </p>
          <div class="roster-header">
            <h3>房间成员</h3>
            <small v-if="!stale && !held(current)">{{ current.online_members }} 人在线</small>
          </div>
          <div v-if="current.members?.length">
            <div class="player" v-for="(player, i) in current.members" :key="i">
              <span class="avatar"
                ><UserRound /><span class="dot" :class="{ ok: !stale && player.online && (!player.self || isUp(current)) }"
              /></span>
              <div>
                <strong>{{ player.self ? '我' : player.hostname }}</strong>
                <p>{{ player.virtual_ip || (player.online ? '在线' : '离线') }}</p>
                <p v-if="!player.self && player.online && isUp(current)" data-testid="member-link">
                  {{ player.connection === 'direct' ? 'P2P 直连' : player.connection === 'relay' ?
                    ('经中继' + (player.relay_index ? ' #' + player.relay_index : '')) : '路径未知' }}
                  <template v-if="player.link_latency_ms != null && (player.connection === 'direct' || player.connection === 'relay')">
                    · {{player.connection === 'relay' ? '首跳' : '直连'}} RTT {{player.link_latency_ms < 1 ? '\u003c 1' : Math.round(player.link_latency_ms)}} ms
                  </template>
                </p>
              </div>
              <small>{{ roles[player.role] }}</small>
            </div>
          </div>
          <p v-else class="empty-roster">此房间仅显示在线人数。</p>
        </section>
        <HealthPanel v-if="dialog==='health'" :diagnostics="diagnostics" :selected="active" :servers="servers" :recovering="mode?.recovering" @refresh="refreshHealth" @back="open('settings')" />
        <CorePanel v-if="dialog === 'core'" :core="core" :installed="!!mode?.installed" :from-settings="fromSettings" :connected="coreLocked"
          :waiting="remember ? waiting.length : 0" @resume="resumeSaved" @back="fromSettings ? open('settings') : close()" />
        <UpdatePanel v-if="dialog==='updates'" :updates="updates" @back="open('settings')" />
        <section v-if="dialog === 'settings' && modePrompt" data-testid="service-confirm">
          <h2>{{ mode?.enabled ? '停用服务模式' : '启用服务模式' }}</h2>
          <p class="hint" v-if="mode?.enabled">
            移除本机的 Orbit 服务。已连接的服务器将由当前客户端接管，退出客户端后连接会中断。
          </p>
          <p class="hint" v-else>
            在此电脑上创建自动启动的 Windows
            服务。当前及今后连接的服务器将保持在线，退出客户端或注销后仍可通信。
          </p>
          <p class="hint">
            切换时将保留当前连接。请只在可信电脑上使用，其他 Windows 用户也可能使用这些网络。
          </p>
          <div class="mode-actions">
            <button class="outline" :disabled="switching" @click="modePrompt = false">取消</button>
            <button class="primary" :disabled="switching" @click="changeService(!mode?.enabled)">
              {{ switching ? '切换中…' : mode?.enabled ? '停用服务' : '启用服务' }}
            </button>
          </div>
        </section>
        <section v-else-if="dialog === 'settings'" data-testid="settings-page">
          <h2>设置</h2>
          <div class="option" v-if="!mode?.enabled">
            <span><strong>自动重连</strong><small>启动时恢复上次已连接的所有服务器</small></span
            ><button
              role="switch"
              class="switch"
              aria-label="启动时自动重连"
              :aria-checked="remember"
              @click="toggleRemember"
            >
              <i />
            </button>
          </div>
          <div class="option" v-if="!demo && mode && !mode.installed">
            <span><strong>开机启动</strong><small>登录 Windows 后在托盘运行</small></span
            ><button
              role="switch"
              class="switch"
              aria-label="开机启动"
              :aria-checked="auto"
              @click="toggleStart"
              :disabled="autoBusy"
            >
              <i />
            </button>
          </div>

          <button
            v-if="mode?.installed"
            class="option"
            data-testid="service-mode"
            :aria-label="mode.enabled ? '停用服务模式' : '服务模式'"
            :disabled="switching"
            @click="modePrompt = true"
          >
            <span
              ><strong>服务模式</strong
              ><small>{{
                !mode.enabled
                  ? '随系统启动，退出后保持连接'
                  : mode.recovering
                    ? '有 ' + mode.recovering + ' 台服务器正在恢复'
                  : mode.running
                    ? '运行中 · 退出后保持连接'
                    : '服务已停止或正在恢复'
              }}</small></span
            >
            <span class="mode-state" :class="{ live: mode.running }"
              >{{ mode.enabled ? '停用' : '启用' }}<ChevronRight
            /></span>
          </button>
          <button
            v-if="mode?.enabled && !mode.running"
            :disabled="switching"
            class="option"
            @click="changeService(true)"
          >
            <RefreshCw />恢复服务
          </button>
          <button
            data-testid="manage-servers"
            class="option"
            @click="open(servers.length ? 'servers' : 'profile')"
          >
            <ServerIcon />服务器管理<ChevronRight />
          </button>
          <button class="option" data-testid="admin" @click="open('admin')">
            <ShieldCheck />{{ active.admin ? '修改管理地址' : '配置管理控制台' }}<ChevronRight />
          </button>
          <button class="option" data-testid="core-settings" @click="open('core')">
            <Cpu />EasyTier 内核<span class="mode-state" :class="{ live: !core.needed }">{{ core.updateAvailable ? '可更新至 ' + core.updateAvailable : core.lastRollback ? '已回退' : core.label }}<ChevronRight /></span>
          </button>
          <div class="tools">
            <button data-testid="diagnostics" @click="open('health')"><Activity />网络诊断</button>
            <button data-testid="updates" @click="open('updates')"><ArrowUpCircle />软件更新<span class="dot ok" v-if="updates.state?.version" aria-label="有可用更新" /></button>
          </div>
          <button v-if="demo" class="option" @click="open('help')">
            <CircleHelp />演示说明<ChevronRight />
          </button>
          <button
            class="option danger"
            data-testid="disconnect"
            v-if="base && !admin"
            @click="apply('disconnect')"
            :disabled="!!busy"
          >
            <Power />断开当前服务器
          </button>
          <button class="option" v-if="!demo" @click="win('quit')"><LogOut />退出 EasyTier Orbit</button>
          <p v-if="error" role="alert">{{ error }}</p>
          <p class="about">EasyTier Orbit {{ version }} · Core {{ coreTitle }}</p>
        </section>

        <section v-if="dialog === 'servers'">
          <h2>服务器管理</h2>
          <ServerList
            :servers="servers"
            :active="active"
            :disabled="!!busy || saving"
            @pick="pick"
            @edit="open('profile', '', $event)"
            @add="open('profile')"
          />
        </section>
        <form v-if="dialog === 'admin' || dialog === 'profile'" @submit.prevent="saveProfile">
          <h2>{{ dialog === 'admin' ? '管理控制台' : editing ? '编辑服务器' : '添加服务器' }}</h2>
          <template v-if="dialog === 'profile'">
            <label
              >服务器名称<span class="input"
                ><ServerIcon /><input
                  ref="focus"
                  v-model="draft.name"
                  data-testid="server-name"
                  maxlength="40"
                  placeholder="选填，默认显示主机名"
                  @input="problem = ''" /></span
            ></label>
            <label
              >设备接入地址<span class="input"
                ><Globe2 /><input
                  v-model="draft.device"
                  data-testid="server-address"
                    @paste="!editing && previewInvite($event)"
                  :disabled="editing?.active"
                  spellcheck="false"
                  autocomplete="off"
                  @input="problem = ''"
                  placeholder="IP:端口或 HTTPS 地址" /></span
            ></label>
            <p v-if="editing?.active" class="hint">请先断开这台服务器，再修改接入地址。</p>
          </template>
          <label
            >管理地址<span v-if="dialog === 'profile' || editing?.admin" class="optional">选填</span>
            <span class="input"
              ><ShieldCheck /><input
                v-model="draft.admin"
                data-testid="admin-address"
                placeholder="管理端 IP:端口或 HTTPS 地址"
                spellcheck="false"
                autocomplete="off"
                @input="problem = ''"
            /></span>
          </label>
          <p class="hint" v-if="dialog === 'admin'">
            {{
              active.name || host ? '当前服务器为 ' + title(active) + '。' : ''
            }}保存后会显示“管理控制台”。只保留地址，不保存管理员密码。
          </p>
          <p class="hint" v-else>配置管理地址可在客户端管理这台服务器。仅需管理时可留空设备接入地址。</p>
          <div class="profile-actions" v-if="editing">
            <button type="button" class="text-btn" data-testid="profile-device-certificate"
              v-if="dialog === 'profile' && ipOrigin(editing.device) && editing.device === draft.device"
              @click="reviewCertificate(editing.device, false)">
              <ShieldCheck />设备证书
            </button>
            <button type="button" class="text-btn" data-testid="profile-admin-certificate"
              v-if="ipOrigin(editing.admin) && editing.admin === draft.admin"
              @click="reviewCertificate(editing.admin, true)">
              <ShieldCheck />管理证书
            </button>
          </div>
          <p role="alert" v-if="problem">{{ problem }}</p>
          <button
            class="primary wide"
            :data-testid="dialog === 'admin' ? 'admin-save' : 'server-save'"
            :disabled="
              saving ||
              !!editing?.pending ||
              (!draft.admin.trim() && !draft.device.trim()) ||
              (dialog === 'admin' && !editing?.admin && !draft.admin.trim())
            "
          >
            {{
              dialog === 'admin' && draft.admin.trim()
                ? '保存并登录'
                : editing
                  ? '保存'
                  : draft.device.trim()
                    ? '保存并连接'
                    : '保存并登录'
            }}
          </button>
          <div v-if="editing && dialog === 'profile'" class="profile-actions">
            <button
                v-if="editing.active || editing.resumePending"
              type="button"
              class="text-btn"
              :disabled="saving"
              data-testid="server-stop"
              @click="stopProfile"
            >
                <Power />{{ editing.resumePending ? '取消自动恢复' : '断开此服务器' }}
            </button>
            <button
              class="text-btn danger-btn"
              type="button"
              data-testid="server-remove"
              :disabled="saving"
              @click="open('remove', '', editing)"
            >
              <Trash2 />移除服务器
            </button>
          </div>
        </form>
        <section v-if="dialog === 'remove' && editing">
          <h2>移除服务器</h2>
          <p class="hint">
            将从本机列表移除「{{ title(editing) }}」{{
              editing.active ? '并断开它的所有房间' : ''
            }}。将保留服务端记录、本机设备身份和已信任的证书。
          </p>
          <p role="alert" v-if="problem">{{ problem }}</p>
          <div class="confirm-actions">
            <button class="outline" :disabled="saving" @click="close">取消</button>
            <button
              class="primary remove"
              data-testid="confirm-remove"
              :disabled="saving"
              @click="removeServer"
            >
              确认移除
            </button>
          </div>
        </section>
        <section v-if="dialog === 'help' && demo">
          <h2>交互演示</h2>
          <p class="hint">所有数据均为示例，页面不会访问真实服务器。请勿输入真实密码。</p>
          <p class="hint">{{ exampleInfo?.help }}</p>
          <button class="primary wide" @click="close">返回</button>
        </section>
      </section>
    </dialog>
    <div v-if="toast" ref="toastElement" popover="manual" class="toast" role="status">{{ toast }}</div>
  </div>
</template>
