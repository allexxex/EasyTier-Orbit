<script setup lang="ts">
import { ref, onMounted, onBeforeUnmount } from 'vue'
import {
  LockKeyhole,
  ShieldCheck,
  RefreshCw,
  LoaderCircle,
  ArrowRight,
  Pencil,
  CircleAlert,
} from '@lucide/vue'
import { certificate, demo, ipOrigin, lock, manage, message, reason } from '../api'
import {
  errors,
  type AdminRoom,
  type AdminDevice,
  type Settings,
  type Relay,
  type Audit,
  type Mutation,
} from './types'
import Rooms from './Rooms.vue'
import Devices from './Devices.vue'
import ServerSettings from './ServerSettings.vue'
import AuditLog from './AuditLog.vue'

const props = defineProps<{ base: string; name: string; device: string }>()
const hint = import.meta.env.MODE === 'showcase' ? '演示密码为 orbit-demo' : ''
const emit = defineEmits<{ lock: []; edit: []; verify: []; notify: [text: string]; changed: [] }>()
const tabs = { rooms: '房间', devices: '设备', settings: '服务器设置', audit: '操作记录' } as const
const tab = ref<keyof typeof tabs>('rooms')
const auth = ref(false),
  busy = ref(false),
  loading = ref(false),
  error = ref(''),
  password = ref('')
const ownerMode = ref(!props.device || demo)
const remember = ref(false), remembered = ref(false), owner = ref(false)
const changing = ref(false), forced = ref(false), currentPassword = ref(''), nextPassword = ref(''), confirmPassword = ref('')
const initialPassword = ref('')
const initialDialog = ref<HTMLDialogElement>()
const context = () => ({ device_origin: props.device, owner: ownerMode.value })
async function reloadRemembered() {
  remembered.value = false
  if (demo || !verified.value) return
  try {
    const result = await api<{remembered: boolean}>('remembered','POST',context())
    remembered.value = result.remembered
    remember.value = result.remembered
  } catch { remember.value = false }
}
async function forgetRemembered() {
  try {
    await api('forget','POST',context())
    remembered.value = remember.value = false
  } catch(e) { failure(e) }
}
function switchAccount() {
  password.value = ''
  error.value = ''
  void reloadRemembered()
}
const details = ref<{
  rooms: AdminRoom[]
  devices: AdminDevice[]
  settings: Settings
  relay: Relay
  audit: Audit[]
}>()
const heading = ref<HTMLElement>()
const verified = ref(!ipOrigin(props.base))
let rev = 0,
  interval = 0,
  disposed = false

async function api<T>(path: string, method = 'GET', body: unknown = null): Promise<T> {
  const res = await manage(props.base, path, method, body)
  if (res.status === 401 && path !== 'login') throw Error('expired')
  if (res.status < 200 || res.status >= 300)
    throw Error(
      (res.data as { error?: string })?.error || (res.status === 401 ? 'unauthorized' : 'server_error'),
    )
  return res.data as T
}
function resetSession() {
  rev++
  details.value = undefined
  auth.value = loading.value = busy.value = false
  password.value = error.value = currentPassword.value = nextPassword.value = confirmPassword.value = initialPassword.value = ''
  changing.value = forced.value = false
  tab.value = 'rooms'
}
function revoked() {
  resetSession()
  verified.value = false
}
function checked() {
  error.value = ''
  verified.value = true
  void reloadRemembered()
}
defineExpose({ checked, revoked })
function failure(e: unknown) {
  const k = reason(e)
  if (k === 'expired') {
    resetSession()
    error.value = '管理会话已过期，请重新登录。'
  } else {
    if (k.startsWith('certificate_') && ipOrigin(props.base)) {
      revoked()
      void lock().catch(() => emit('notify', '请退出应用以清除管理会话。'))
    }
    error.value = Object.hasOwn(errors, k) ? errors[k] : message(e)
  }
}
async function login(saved = false) {
  if (busy.value || disposed) return
  if (!verified.value) return emit('verify')
  if (!saved && !password.value) return
  const secret = password.value
  password.value = ''
  error.value = ''
  busy.value = true
  const id = ++rev
  try {
    if (import.meta.env.MODE === 'showcase' && demo)
      (await import('../sample')).pair(props.base, props.device)
    if (id !== rev) return
    const result = await api<{ owner?: boolean; must_change_password?: boolean; remembered?: boolean; storage_warning?: boolean }>('login', 'POST', { ...context(), password: secret, use_saved: saved, remember: remember.value })
    if (id !== rev) return
    owner.value = result?.owner ?? ownerMode.value
    remembered.value = !!result?.remembered
    if (result?.storage_warning) emit('notify','密码记忆保存失败，请检查 Windows 凭据管理器。')
    if (result?.must_change_password) {
      forced.value = changing.value = true
      return
    }
    auth.value = true
    await refresh()
  } catch (e) {
    if (id === rev) { failure(e); if (saved) void reloadRemembered() }
  } finally {
    if (!disposed) busy.value = false
  }
}
async function changePassword() {
  if (busy.value || !changing.value) return
  const current = currentPassword.value, next = nextPassword.value
  if (new TextEncoder().encode(next).length < 12 || new TextEncoder().encode(next).length > 72 || !next.trim() || next === current) {
    error.value = '新密码须为 12–72 个 UTF-8 字节，且不能与旧密码相同。'; return
  }
  if (next !== confirmPassword.value) { error.value = '两次输入的新密码不一致。'; return }
  busy.value = true
  error.value = ''
  currentPassword.value = nextPassword.value = confirmPassword.value = ''
  try {
    await api(owner.value ? 'password' : 'device-password','POST',{current_password:current,new_password:next})
    resetSession()
    password.value = next
    emit('notify','密码已修改，正在重新登录。')
    await login()
  } catch(e) { failure(e) }
  finally { busy.value = false }
}
function dismissChange() {
  if (forced.value) { void lock(); resetSession(); return }
  changing.value = false
  currentPassword.value = nextPassword.value = confirmPassword.value = ''
  error.value = ''
}
async function refresh(manual = false) {
  if (!auth.value || disposed) return
  const id = ++rev
  loading.value = true
  try {
    const [rooms, devices, settings, relay, audit] = await Promise.all([
      api<AdminRoom[]>('rooms'),
      api<AdminDevice[]>('devices'),
      api<Settings>('settings'),
      tab.value === 'settings'
        ? api<Relay>('relay-networks')
        : (details.value?.relay ?? { pool_enabled: false, available: 0, networks: [] }),
      tab.value === 'audit' ? api<Audit[]>('audit') : (details.value?.audit ?? []),
    ])
    if (id !== rev) return
    if (
      !Array.isArray(rooms) ||
      !Array.isArray(devices) ||
      !settings ||
      !relay ||
      !Array.isArray(audit)
    )
      throw Error('invalid_response')
    for (const r of rooms) {
      r.members ??= []
      r.rules ??= []
      r.services ??= []
    }
    relay.networks ??= []
    settings.peers ??= []
    details.value = { rooms, devices, settings, relay, audit }
    readyTab.value = tab.value
    error.value = ''
    if (manual) emit('notify', '已刷新')
  } catch (e) {
    if (id === rev) failure(e)
  } finally {
    if (id === rev) loading.value = false
  }
}
const readyTab = ref<keyof typeof tabs>()
const mutate: Mutation = async (path, method, body) => {
  if (disposed || !auth.value || busy.value) return false
  ++rev
  loading.value = false
  busy.value = true
  error.value = ''
  try {
    const result = await api<{initial_admin_password?: string}>(path, method, body)
    if (disposed) return false
    if (result?.initial_admin_password) initialPassword.value = result.initial_admin_password
    emit('changed')
    await refresh()
    if (initialPassword.value && auth.value) { await import('vue').then(v=>v.nextTick()); initialDialog.value?.showModal() }
    if (!disposed && auth.value) emit('notify', error.value ? '已提交，请刷新确认' : '已保存')
    return true
  } catch (e) {
    if (!disposed) {
      failure(e)
      emit('notify', error.value)
    }
    return false
  } finally {
    busy.value = false
  }
}
function choose(next: keyof typeof tabs) {
  if (busy.value || tab.value === next) return
  tab.value = next
  heading.value?.scrollTo(0, 0)
  void refresh()
}
onMounted(() => {
  if (verified.value) void reloadRemembered()
  if (!verified.value) {
    const id = rev
    busy.value = true
    void certificate(props.base, 'status')
      .then((info) => {
        if (id === rev) { verified.value = info.trusted; if (info.trusted) void reloadRemembered() }
      })
      .catch((e) => {
        if (id === rev) error.value = message(e)
      })
      .finally(() => {
        if (id === rev) busy.value = false
      })
  }
  interval = window.setInterval(() => {
    if (
      !document.hidden &&
      auth.value &&
      !busy.value &&
      !loading.value &&
      !document.querySelector('dialog[open]') &&
      tab.value !== 'settings'
    )
      void refresh()
  }, 12000)
})
onBeforeUnmount(() => {
  disposed = true
  rev++
  clearInterval(interval)
  password.value = currentPassword.value = nextPassword.value = confirmPassword.value = initialPassword.value = ''
})
</script>

<template>
  <main v-if="changing" class="screen">
    <form class="connect" @submit.prevent="changePassword">
      <div class="form-emblem"><LockKeyhole /></div>
      <h1>{{ forced ? '首次登录：修改初始密码' : '修改管理员密码' }}</h1>
      <p v-if="forced" class="hint">当前凭证只能用于修改密码。设置新密码后才能进入控制台。</p>
      <label>当前密码<span class="input"><input type="password" v-model="currentPassword" required autocomplete="current-password" :disabled="busy" /></span></label>
      <label>新密码<span class="input"><input type="password" v-model="nextPassword" required autocomplete="new-password" :disabled="busy" /></span></label>
      <label>确认密码<span class="input"><input type="password" v-model="confirmPassword" required autocomplete="new-password" :disabled="busy" /></span></label>
      <p v-if="error" role="alert">{{ error }}</p>
      <button class="primary wide" :disabled="busy">保存新密码</button>
      <button type="button" class="text-btn" :disabled="busy" @click="dismissChange">{{ forced ? '退出登录' : '取消' }}</button>
    </form>
  </main>
  <main v-else-if="!auth" class="screen">
    <form @submit.prevent="login(false)" class="connect">
      <div class="form-emblem"><ShieldCheck /></div>
      <h1>管理员登录</h1>
      <p class="endpoint">{{ name }} · {{ base }}</p>
      <p class="hint" v-if="!verified">IP 直连使用 HTTPS。请先核对管理端证书，再输入密码。</p>
      <label v-if="verified && device && !demo" class="hint">
        <input type="checkbox" v-model="ownerMode" :disabled="busy" @change="switchAccount" /> 使用服务器所有者（初始部署/应急管理）密码
      </label>
      <p v-if="verified && !ownerMode && !demo" class="hint">使用本机在该服务器报到后，由所有者分配的独立管理员密码。</p>
      <label v-if="verified"
        >{{ ownerMode ? '服务器所有者密码' : '本机管理员密码' }}
        <span class="input"
          ><LockKeyhole /><input
            type="password"
            autocomplete="off"
            v-model="password"
            placeholder="输入管理员密码"
            required
            data-testid="admin-password"
            :disabled="busy"
            @input="error = ''"
        /></span>
      </label>
      <label v-if="verified && !demo" class="hint"><input type="checkbox" v-model="remember" :disabled="busy" /> 记住密码（Windows 凭据管理器）</label>
      <div v-if="verified && remembered" class="hint">
        <button type="button" class="text-btn" :disabled="busy" @click="login(true)">使用已记住密码登录</button>
        <button type="button" class="text-btn" :disabled="busy" @click="forgetRemembered">忘记已保存密码</button>
      </div>
      <p class="hint" v-if="demo && verified">{{ hint }}</p>
      <p v-if="error" role="alert"><CircleAlert />{{ error }}</p>
      <button v-if="!verified" class="primary wide" data-testid="admin-verify" :disabled="busy">
        <ShieldCheck />核对服务器证书
      </button>
      <button v-else class="primary wide" data-testid="admin-login" :disabled="!password || busy">
        <LoaderCircle class="spin" v-if="busy" />登录控制台<ArrowRight v-if="!busy" />
      </button>
      <button class="text-btn" type="button" @click="emit('edit')" :disabled="busy">
        <Pencil />修改管理地址
      </button>
    </form>
  </main>
  <main v-else class="workspace" ref="heading">
    <div class="page console" :data-testid="details ? 'admin-ready' : 'admin-loading'">
      <div class="page-head">
        <div class="admin-title">
          <h1>管理控制台</h1>
          <small :title="base">{{ base }}</small>
        </div>
        <div class="admin-controls">
          <button
            class="icon-btn"
            :disabled="busy || loading"
            aria-label="刷新管理数据"
            @click="refresh(true)"
          >
            <RefreshCw :class="{ spin: loading }" />
          </button>
          <button type="button" class="outline" :disabled="busy" @click="changing = true; forced = false"><LockKeyhole />修改密码</button>
          <button type="button" class="outline" data-testid="admin-lock" @click="emit('lock')">
            <LockKeyhole />锁定并返回
          </button>
        </div>
      </div>
      <nav aria-label="管理功能">
        <button
          v-for="(name, id) in tabs"
          :key="id"
          :data-testid="'admin-' + id"
          :aria-current="tab === id ? 'page' : undefined"
          :disabled="busy"
          @click="choose(id)"
        >
          {{ name }}
        </button>
      </nav>
      <p v-if="error" role="alert">
        <CircleAlert />{{ error }}
        <button @click="refresh(true)" :disabled="busy || loading">重新加载</button>
      </p>
      <section v-if="details && readyTab === tab" :data-panel="tab">
        <Rooms
          v-if="tab === 'rooms'"
          :device-origin="device"
          :admin-origin="base"
          @notify="emit('notify', $event)"
          :rooms="details.rooms"
          :devices="details.devices"
          :busy="busy"
          :mutate="mutate"
        />
        <Devices
          v-if="tab === 'devices'"
          :owner="owner"
          :rooms="details.rooms"
          :devices="details.devices"
          :busy="busy"
          :mutate="mutate"
        />
        <ServerSettings
          v-if="tab === 'settings'"
          :settings="details.settings"
          :relay="details.relay"
          :failure="error"
          :busy="busy"
          :mutate="mutate"
        />
        <AuditLog
          v-if="tab === 'audit'"
          :audit="details.audit"
          :devices="details.devices"
          :rooms="details.rooms"
        />
      </section>
      <p v-else-if="loading" class="load"><LoaderCircle class="spin" />加载管理数据…</p>
    </div>
    <dialog ref="initialDialog" @close="initialPassword = ''">
      <div class="dialog-body">
        <h2>管理员初始密码（仅显示一次）</h2>
        <p>请通过安全渠道交给该设备使用者。首次登录必须修改，关闭后无法再次查看。</p>
        <label>初始密码<input readonly :value="initialPassword" autocomplete="off" /></label>
        <button class="primary wide" type="button" @click="initialDialog?.close()">我已记录</button>
      </div>
    </dialog>
  </main>
</template>
<style scoped>
.endpoint {
  overflow-wrap: anywhere;
  user-select: text;
}
.console {
  padding-top: clamp(21px, 4vh, 40px);
}
.admin-title {
  min-width: 0;
}
.admin-title small {
  display: block;
  user-select: text;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  margin-top: 3px;
  font-size: 12px;
}
.admin-controls {
  display: flex;
  align-items: center;
  gap: 12px;
  flex-shrink: 0;
}
.admin-controls .outline {
  font-size: 13px;
  min-height: 34px;
  padding: 0 12px;
}
.admin-controls svg {
  width: 16px;
}
nav {
  display: flex;
  gap: clamp(12px, 2.6vw, 32px);
  border-bottom: 1px solid var(--hair);
  margin: 12px 0 18px;
}
nav button {
  color: #647187;
  border-radius: 0;
  padding: 12px 2px;
  position: relative;
  font-weight: 500;
}
nav button[aria-current],
nav button:hover {
  color: var(--blue);
}
nav button[aria-current]::after {
  content: '';
  position: absolute;
  bottom: -1px;
  left: 0;
  right: 0;
  height: 2px;
  background: currentColor;
  border-radius: 4px;
}
.load {
  display: flex;
  align-items: center;
  justify-content: center;
  gap: 8px;
  padding-block: 42px;
}
[role='alert'] {
  margin-bottom: 12px;
}
[role='alert'] button {
  color: var(--blue);
}
</style>
