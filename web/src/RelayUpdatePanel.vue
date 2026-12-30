<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { RefreshCw, Download, RadioTower } from '@lucide/vue'
import { call, notice, refresh, ui } from './store'
import type { RelayUpdate } from './model'

const props = defineProps<{ status: RelayUpdate; owner: boolean }>()
type Action = 'check' | 'apply' | 'enable' | 'disable' | 'cancel'
const channel = ref(props.status.channel)
const sending = ref(false)
const localError = ref('')
const confirming = ref(false)
const bound = computed(() => props.status.nodes.filter((node) => node.bound))
const online = computed(() => bound.value.filter((node) => node.online).length)
const pending = computed(() => sending.value || ui.busy)
const queued = computed(() => bound.value.some((node) => node.pending && !node.running))
const labels: Record<string, string> = {
  idle: '等待检查', checking: '检查中', updating: '更新中', updated: '更新成功',
  up_to_date: '已是最新版本', available: '有可用更新', failed: '更新失败', rolled_back: '已回退',
}

watch(() => props.status.channel, (value) => { channel.value = value })
watch(
  () => [props.owner, props.status.busy, channel.value, bound.value.map((n) => n.endpoint).join(',')].join('|'),
  () => { confirming.value = false }
)

function state(node: RelayUpdate['nodes'][number]) {
  if (!node.bound) return node.enrolling ? '等待首次连接' : '未接入更新'
  if (node.expired) return '任务超时，请重新检查'
  if (node.pending) {
    if (!node.running) return node.pending === 'apply' ? '等待更新' : '等待检查'
    return node.pending === 'apply' ? '正在更新' : '正在检查'
  }
  return labels[node.result] || '等待检查'
}

async function request(action: Action) {
  if (!props.owner || pending.value) return
  if ((action === 'apply' || action === 'check') && (props.status.busy || !bound.value.length)) return
  if (action === 'apply' && !confirming.value) {
    confirming.value = true
    return
  }
  confirming.value = false
  sending.value = true
  localError.value = ''
  try {
    const result = await call<{ accepted: boolean; queued: number }>('relay-update', 'POST', {
      action, channel: channel.value,
    })
    if (!result.accepted) throw Error('中继更新请求未被受理。')
    if (action === 'apply' || action === 'check') notice('已为 ' + result.queued + ' 台中继安排' + (action === 'apply' ? '更新' : '检查'))
    else if (action === 'cancel') notice('已取消待领取任务，已开始的操作将继续执行。')
    else notice('中继自动更新设置已保存')
    await refresh()
  } catch (e) {
    localError.value = (e as Error).message
  } finally {
    sending.value = false
  }
}
</script>

<template>
  <section class="panel pad stack" data-testid="relay-update-panel">
    <h2><RadioTower />中继更新</h2>
    <p>已接入 {{ bound.length }} / {{ status.nodes.length }} 台 · {{ online }} 台在线 · 自动更新{{ status.enabled ? '开启' : '关闭' }}</p>
    <small>统一更新各机的中继程序和 EasyTier 内核。开启后，每天按主控当地时间 04:15 后逐台更新。离线节点可在 24 小时内上线领取任务。</small>
    <div v-if="status.nodes.length" class="nodes">
      <div v-for="node in status.nodes" :key="node.endpoint" class="node" data-testid="relay-update-node">
        <div class="row flow">
          <strong>{{ node.endpoint }}</strong>
          <small v-if="node.bound">{{ node.online ? '在线' : '离线' }}</small>
          <span class="spacer" />
          <span :class="{ danger: node.expired || ['failed','rolled_back'].includes(node.result) && !node.pending }">{{ state(node) }}</span>
        </div>
        <template v-if="node.bound">
          <small>
            中继 {{ node.version }}<template v-if="node.available"> → {{ node.available }}</template>
            · 内核 {{ node.core_version }}<template v-if="node.core_available"> → {{ node.core_available }}</template>
          </small>
          <small v-if="node.last_seen">最近联系 {{ new Date(node.last_seen * 1000).toLocaleString('zh-CN') }}</small>
        </template>
      </div>
    </div>
    <small v-if="!status.nodes.length">请先在新房间默认设置中添加并保存中继地址。</small>
    <small v-else-if="bound.length < status.nodes.length">在「部署中继」中勾选「加入面板统一更新」，通过新版安装器接入。未接入的节点保持原状。</small>
    <p v-if="!owner">只有服务器所有者可以修改中继更新设置。</p>
    <template v-else>
      <label>更新通道
        <select v-model="channel" aria-label="中继更新通道" :disabled="pending">
          <option value="stable">稳定版</option>
          <option value="preview">公开测试候选版</option>
        </select>
      </label>
      <div class="row flow">
        <button class="btn" :disabled="pending || status.busy || !bound.length" data-testid="fleet-check" @click="request('check')"><RefreshCw />检查全部</button>
        <button class="btn" :disabled="pending || status.busy || !bound.length" data-testid="fleet-apply" @click="request('apply')"><Download />全部更新</button>
        <button class="btn" :disabled="pending" data-testid="fleet-toggle" @click="request(status.enabled ? 'disable' : 'enable')">{{ status.enabled ? '关闭自动更新' : '开启自动更新' }}</button>
        <button v-if="status.enabled && channel !== status.channel" class="btn" :disabled="pending" @click="request('enable')">保存更新通道</button>
        <button v-if="queued" class="btn" :disabled="pending" data-testid="fleet-cancel" @click="request('cancel')">取消待执行任务</button>
      </div>
      <div v-if="confirming" class="stack">
        <p>将逐台更新已接入的 {{ bound.length }} 台中继及其内核，可能短暂中断游戏。离线节点上线后也会执行。</p>
        <div class="row flow">
          <button class="btn primary" :disabled="pending || status.busy" data-testid="fleet-confirm" @click="request('apply')">确认全部更新</button>
          <button class="btn" @click="confirming = false">取消</button>
        </div>
      </div>
      <small v-if="status.busy">节点约每分钟联系一次主控。取消或关闭自动更新只撤销尚未领取的任务。</small>
    </template>
    <p v-if="localError" class="danger" role="alert">{{ localError }}</p>
  </section>
</template>

<style scoped>
.nodes { display: grid; gap: 1px; border: 1px solid var(--line); border-radius: 10px; overflow: hidden; background: var(--line); }
.node { display: grid; gap: 5px; padding: 12px; background: var(--sub); overflow-wrap: anywhere; }
.node strong { font-variant-numeric: tabular-nums; }
</style>
