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
import { demo, manage, message, reason } from '../api'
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
const emit = defineEmits<{ lock: []; edit: []; notify: [text: string]; changed: [] }>()
const tabs = { rooms: '房间', devices: '设备', settings: '服务器设置', audit: '操作记录' } as const
const tab = ref<keyof typeof tabs>('rooms')
const auth = ref(false),
  busy = ref(false),
  loading = ref(false),
  error = ref(''),
  password = ref('')
const details = ref<{
  rooms: AdminRoom[]
  devices: AdminDevice[]
  settings: Settings
  relay: Relay
  audit: Audit[]
}>()
const heading = ref<HTMLElement>()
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
function failure(e: unknown) {
  const k = reason(e)
  if (k === 'expired') {
    rev++
    details.value = undefined
    auth.value = loading.value = busy.value = false
    tab.value = 'rooms'
    error.value = '管理会话已过期，请重新登录。'
  } else error.value = Object.hasOwn(errors, k) ? errors[k] : message(e)
}
async function login() {
  if (busy.value || !password.value || disposed) return
  const secret = password.value
  password.value = ''
  error.value = ''
  busy.value = true
  const id = ++rev
  try {
    if (import.meta.env.MODE === 'showcase' && demo)
      (await import('../sample')).pair(props.base, props.device)
    if (id !== rev) return
    await api('login', 'POST', { password: secret })
    if (id !== rev) return
    auth.value = true
    await refresh()
  } catch (e) {
    if (id === rev) failure(e)
  } finally {
    if (!disposed) busy.value = false
  }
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
    if (!Array.isArray(rooms) || !Array.isArray(devices) || !settings || !relay || !Array.isArray(audit))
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
    await api(path, method, body)
    if (disposed) return false
    emit('changed')
    await refresh()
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
  password.value = ''
})
</script>

<template>
  <main v-if="!auth" class="screen">
    <form @submit.prevent="login" class="connect">
      <div class="form-emblem"><ShieldCheck /></div>
      <h1>管理员登录</h1>
      <p class="endpoint">{{ name }} · {{ base }}</p>
      <label
        >管理员密码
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
      <p class="hint" v-if="demo">{{ hint }}</p>
      <p v-if="error" role="alert"><CircleAlert />{{ error }}</p>
      <button class="primary wide" data-testid="admin-login" :disabled="!password || busy">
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
