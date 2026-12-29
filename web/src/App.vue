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
import { ui, demo, open, close, navigate, poll, refresh, login, details, menu } from './store'
import { art, types, roomState, type Kind } from './model'

const tabs = [
  ['rooms', '房间管理', LayoutGrid],
  ['devices', '设备管理', Monitor],
  ['logs', '操作日志', History],
  ['settings', '全局设置', Settings],
] as const
const pw = ref(''),
  visible = ref(false),
  kind = ref<Kind | ''>('')
const rooms = computed(() => ui.rooms.filter((r) => !kind.value || r.type === kind.value))
const needsRelay = computed(() => ui.settings?.quick_setup && !ui.settings.peers.length)
let interval: number
async function submit() {
  await login(pw.value)
  pw.value = ''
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
  <div v-if="!ui.auth" class="login">
    <form class="panel login-box" @submit.prevent="submit">
      <img :src="art.alpine" alt="" />
      <div class="pad stack">
        <h1>
          EasyTier
          <span class="accent">Rooms</span>
        </h1>
        <p>{{ demo ? '离线演示 · 无需输入密码' : '请使用管理员密码登录房间管理端' }}</p>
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
        <p v-if="ui.error" class="danger" role="alert">{{ ui.error }}</p>
        <button class="btn primary" :disabled="ui.busy">
          {{ demo ? '进入演示' : ui.busy ? '登录中…' : '登录' }}
          <ArrowRight />
        </button>
      </div>
    </form>
  </div>
  <div v-else class="app" @click="ui.menu = ''" :inert="!!ui.drawer || !!ui.modal">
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
