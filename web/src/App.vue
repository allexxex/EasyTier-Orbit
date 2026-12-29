<script setup lang="ts">
import { ref, computed, onMounted, onBeforeUnmount, watch } from 'vue'
import {
  LayoutGrid,
  Monitor,
  History,
  Settings,
  ChevronDown,
  Plus,
  Grid2X2,
  List,
  Activity,
  LogOut,
  X,
  Eye,
  EyeOff,
  LockKeyhole,
  ArrowRight,
  CheckCircle2,
  CircleAlert,
  RefreshCw,
  Network,
  Layers,
  LoaderCircle,
} from '@lucide/vue'
import RoomCard from './RoomCard.vue'
import DevicePool from './DevicePool.vue'
import RoomDetail from './RoomDetail.vue'
import Dialogs from './Dialogs.vue'
import Manage from './Manage.vue'
import Portrait from './Portrait.vue'
import Overlay from './Overlay.vue'
import { ui, demo, open, close, navigate, poll, refresh, login, details, menu, changeAdminPassword, logout, notice } from './store'
import { art, types, roomState, type Kind } from './model'

const tabs = [
  ['rooms', '房间管理', LayoutGrid],
  ['devices', '设备管理', Monitor],
  ['logs', '操作日志', History],
  ['settings', '全局设置', Settings],
] as const
const ownerLogin = ref(true), deviceId = ref(''), remember = ref(false)
const current = ref(''), next = ref(''), confirmation = ref('')
type SavedCredential = Credential & {password: string}
type PasswordConstructor = new (data: {id:string; password:string; name?:string}) => SavedCredential
const passwordApi = () => (window as unknown as {PasswordCredential?: PasswordConstructor}).PasswordCredential
async function saveInBrowser(secret: string) {
  if (!remember.value || !ui.auth || demo) return
  const ctor = passwordApi()
  if (!window.isSecureContext || !ctor || !navigator.credentials) {
    notice('请通过浏览器的密码管理器保存密码；本页面不会明文保存。')
    return
  }
  try { await navigator.credentials.store(new ctor({id:ownerLogin.value ? 'owner' : deviceId.value.trim(),password:secret,name:'EasyTier Orbit'})) }
  catch { notice('无法保存到浏览器密码管理器，可使用浏览器自带的密码保存提示。',true) }
}
async function savedLogin() {
  if (!passwordApi() || !window.isSecureContext) { notice('请使用浏览器的自动填充功能。'); return }
  try {
    const result = await navigator.credentials.get({password:true, mediation:'optional'} as CredentialRequestOptions) as SavedCredential | null
    if (!result || !result.password) return
    ownerLogin.value = result.id === 'owner'
    deviceId.value = ownerLogin.value ? '' : result.id
    pw.value = result.password
    remember.value = true
    await submit()
  } catch { notice('无法读取已保存密码，请手动输入。',true) }
}
async function forceChange() {
  if (ui.busy) return
  const secret = next.value, old = current.value
  if (secret !== confirmation.value || new TextEncoder().encode(secret).length < 12 || new TextEncoder().encode(secret).length > 72 || !secret.trim() || secret === old) {
    ui.error = '密码须为 12–72 个 UTF-8 字节、两次输入一致且不同于旧密码。'; return
  }
  current.value = next.value = confirmation.value = ''
  try {
    await changeAdminPassword(old,secret)
    await login(secret,ownerLogin.value ? '' : deviceId.value.trim())
    await saveInBrowser(secret)
  } catch(e) { ui.error = (e as Error).message }
}
const pw = ref(''),
  visible = ref(false),
  kind = ref<Kind | ''>('')
const rooms = computed(() => ui.rooms.filter((r) => !kind.value || r.type === kind.value))
const needsRelay = computed(() => ui.settings?.quick_setup && !ui.settings.peers.length)
let interval: number
async function submit() {
  const secret = pw.value
  pw.value = ''
  await login(secret,ownerLogin.value ? '' : deviceId.value.trim())
  await saveInBrowser(secret)
}
function escape(e: KeyboardEvent) {
  if (e.key !== 'Escape' || ui.busy) return
  if (ui.menu) ui.menu = ''
  else if (ui.modal) close()
  else ui.drawer = ''
}
watch(
  () => ui.auth,
  () => {
    kind.value = ''
    visible.value = false
  }
)
watch(
  () => ui.rooms.map((r) => r.id),
  (ids, old) => {
    if (ids.some((id) => !old.includes(id))) kind.value = ''
  }
)
watch(
  () => ui.modal || ui.drawer,
  (val) => document.body.classList.toggle('locked', !!val)
)
onMounted(() => {
  poll()
  if (!demo) interval = window.setInterval(poll, 5000)
  document.addEventListener('visibilitychange', poll)
  document.addEventListener('keydown', escape)
})
onBeforeUnmount(() => {
  clearInterval(interval)
  document.removeEventListener('visibilitychange', poll)
  document.removeEventListener('keydown', escape)
})
</script>
<template>
  <div v-if="ui.forcePassword" class="login">
    <form class="panel login-box" @submit.prevent="forceChange">
      <div class="pad stack">
        <h1>首次登录：修改初始密码</h1>
        <p>设置新密码后才可访问管理端。</p>
        <label>当前初始密码<input type="password" v-model="current" required autocomplete="current-password" /></label>
        <label>新密码<input type="password" v-model="next" required autocomplete="new-password" /></label>
        <label>确认新密码<input type="password" v-model="confirmation" required autocomplete="new-password" /></label>
        <p v-if="ui.error" role="alert" class="danger">{{ ui.error }}</p>
        <button class="btn primary" :disabled="ui.busy">保存新密码</button>
        <button type="button" class="btn" :disabled="ui.busy" @click="logout">退出登录</button>
      </div>
    </form>
  </div>
  <div v-else-if="!ui.auth" class="login">
    <form class="panel login-box" @submit.prevent="submit">
      <img :src="art.alpine" alt="" />
      <div class="pad stack">
        <h1>
          EasyTier
          <span class="accent">Rooms</span>
        </h1>
        <p>{{ demo ? '离线演示 · 无需输入密码' : '请使用独立管理员账号或服务器所有者登录' }}</p>
        <label v-if="!demo"><input type="checkbox" v-model="ownerLogin" /> 使用服务器所有者密码（部署/应急管理）</label>
        <label v-if="!demo && !ownerLogin">设备 ID<input required v-model.trim="deviceId" name="username" autocomplete="username" placeholder="管理员设备 ID" /></label>
        <label class="search" v-if="!demo">
          <LockKeyhole />
          <input
            :type="visible ? 'text' : 'password'"
            v-model="pw"
            autocomplete="current-password"
            autofocus
            required
            placeholder="管理员密码"
            aria-label="管理员密码"
          />
          <button type="button" @click="visible = !visible" :aria-label="visible ? '隐藏密码' : '显示密码'">
            <component :is="visible ? EyeOff : Eye" />
          </button>
        </label>
        <label v-if="!demo"><input type="checkbox" v-model="remember" /> 记住密码（由浏览器安全保存）</label>
        <button v-if="!demo" type="button" class="btn" :disabled="ui.busy" @click="savedLogin">使用浏览器保存的密码</button>
        <p v-if="ui.error" class="danger" role="alert">{{ ui.error }}</p>
        <button class="btn primary" :disabled="ui.busy">
          {{ demo ? '进入演示' : ui.busy ? '登录中…' : '登录' }}
          <ArrowRight />
        </button>
      </div>
    </form>
  </div>
  <div v-else class="app" @click="ui.menu = ''" :inert="!!ui.drawer || !!ui.modal || !!ui.initialPassword">
    <header>
      <div class="wrap bar">
        <button class="brand" @click="navigate('rooms')" aria-label="EasyTier 房间管理首页">
          <svg width="37" height="38" viewBox="0 0 40 40" fill="none" aria-hidden="true">
            <path d="M20 2 39 12 20 22 1 12Z" fill="#66f6d0" />
            <path d="m1 20 6-3.2 13 7 13-7 6 3.2-19 10Z" fill="#3bdcbe" />
            <path d="m1 28 6-3.2 13 7 13-7 6 3.2-19 10Z" fill="#21ad9e" />
            <path d="m20 8 7.5 4-7.5 4-7.5-4Z" fill="#122b2c" />
          </svg>
          EasyTier
        </button>
        <nav>
          <button
            v-for="[key, title, icon] of tabs"
            :key="key"
            :class="{ chosen: ui.page === key }"
            @click="navigate(key)"
          >
            <component :is="icon" />
            {{ title }}
          </button>
        </nav>
        <button class="sync" @click="open('delivery')" title="查看配置下发结果">
          <i class="dot" :class="{ bad: ui.syncError }" />
          {{ ui.syncError ? '同步异常' : demo ? '演示模式' : ui.settings?.lab ? '本机实验' : '下发状态' }}
        </button>
        <div class="user">
          <button class="profile" @click.stop="menu('profile')" aria-label="管理员菜单">
            <Portrait id="A" />
            <span>管理员</span>
            <ChevronDown :size="15" />
          </button>
          <div v-if="ui.menu === 'profile'" class="menu">
            <button @click="open('delivery')">
              <Activity />
              下发状态
            </button>
            <button @click="refresh(true)">
              <RefreshCw />
              立即刷新
            </button>
            <button @click="open('logout')">
              <LogOut />
              退出登录
            </button>
          </div>
        </div>
      </div>
    </header>
    <main class="wrap">
      <div class="sync-error" v-if="ui.syncError">
        <CircleAlert />
        {{ ui.syncError }}
        <button @click="refresh(true)">重新连接</button>
      </div>
      <div v-if="ui.loading" class="empty">
        <LoaderCircle class="spin" />
        正在同步…
      </div>
      <div v-else-if="ui.page === 'rooms'" class="workspace">
        <section class="hall">
          <div class="toolbar">
            <h1>房间大厅</h1>
            <span class="count">{{ ui.rooms.length }}</span>
            <div class="spacer" />
            <div class="filter">
              <button class="filter-btn" @click.stop="menu('types')">
                {{ kind ? types[kind] : '全部类型' }}
                <ChevronDown :size="15" />
              </button>
              <div class="menu" v-if="ui.menu === 'types'">
                <button @click="kind = ''">全部类型</button>
                <button v-for="(t, k) in types" :key="k" @click="kind = k">{{ t }}</button>
              </div>
            </div>
            <div class="switch">
              <button :class="{ selected: !ui.list }" @click="ui.list = false" aria-label="卡片视图">
                <Grid2X2 />
              </button>
              <button :class="{ selected: ui.list }" @click="ui.list = true" aria-label="列表视图">
                <List />
              </button>
            </div>
            <button v-if="needsRelay" class="btn primary" @click="navigate('settings')">
              <Network />
              添加中继
            </button>
            <button v-else class="btn primary" @click="open('edit')">
              <Plus />
              创建房间
            </button>
          </div>
          <div class="grid" :class="{ list: ui.list }">
            <RoomCard v-for="r of rooms" :key="r.id" :r="r" />
          </div>
          <div class="empty panel" v-if="!rooms.length && needsRelay">
            <Network class="accent" />
            <h2>管理端已就绪</h2>
            <p>前往全局设置添加中继节点，部署后即可创建房间。</p>
            <button class="btn" @click="navigate('settings')">配置中继 <ArrowRight /></button>
          </div>
          <div class="empty panel" v-else-if="!rooms.length">
            <Layers />
            {{ kind ? '还没有此类房间' : '创建第一个房间，开始分配设备' }}
            <button class="btn" @click="kind ? (kind = '') : open('edit')">
              {{ kind ? '查看全部' : '创建房间' }}
            </button>
          </div>
          <footer>
            <span>
              <Network />
              {{ ui.rooms.filter((r) => roomState(r) === '运行中').length }} 个房间运行中
            </span>
            <button @click="open('delivery')">
              <Activity />
              查看下发状态
            </button>
            <span class="spacer" />
            <button @click="refresh(true)" title="立即刷新">
              <RefreshCw />
              {{ demo ? '本地演示数据' : '上次同步 ' + ui.last }}
            </button>
          </footer>
        </section>
        <DevicePool />
      </div>
      <Manage v-else :key="ui.page" />
    </main>
  </div>
  <Overlay v-if="ui.initialPassword" title="管理员初始密码" @dismiss="ui.initialPassword = ui.initialDevice = ''">
    <div class="stack pad">
      <h2>管理员初始密码（仅显示一次）</h2>
      <p>请通过安全渠道交给该设备的使用者，首次登录必须修改密码。</p>
      <label>设备 ID<input readonly :value="ui.initialDevice" /></label>
      <label>初始密码<input readonly :value="ui.initialPassword" autocomplete="off" /></label>
      <button class="btn primary" type="button" @click="ui.initialPassword = ui.initialDevice = ''">我已记录</button>
    </div>
  </Overlay>
  <RoomDetail v-if="details" :key="details.id" :r="details" />
  <Dialogs v-if="ui.modal" :key="[ui.modal, ui.did, ui.rid].join('/')" />
  <Transition>
    <div class="toast" v-if="ui.toast" role="status">
      <component :is="ui.alert ? CircleAlert : CheckCircle2" :class="ui.alert ? 'danger' : 'accent'" />
      {{ ui.toast }}
      <button class="icon" aria-label="关闭提示" @click="ui.toast = ''"><X /></button>
    </div>
  </Transition>
</template>
