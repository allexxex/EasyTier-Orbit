<script setup lang="ts">
import { onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { Copy, Download, KeyRound } from '@lucide/vue'
import { call, notice, ui } from './store'
import { deviceOrigin, errors } from './model'
const props = defineProps<{ endpoint: string }>()
const emit = defineEmits<{ dismiss: [] }>()
type Ticket = { code: string; expires_at: string; device_url: string }
type Profile = { role: string; local_relay: string; relays: { id: string; endpoint: string }[] }
const port = ref(21010)
const managed = ref(true)
const error = ref('')
const ticket = ref<Ticket>()
const downloaded = ref('')
const manual = ref<HTMLInputElement>()
const allowed = window.isSecureContext || ['localhost', '127.0.0.1', '[::1]'].includes(location.hostname)
let revision = 0
let expiry: number
function reset() {
  ++revision
  window.clearTimeout(expiry)
  ticket.value = undefined
  downloaded.value = ''
  error.value = ''
}
watch([port, managed, () => ui.settings?.device_url, () => ui.owner], reset)
onMounted(() => window.addEventListener('pagehide', reset))
onBeforeUnmount(() => {
  reset()
  window.removeEventListener('pagehide', reset)
})
function expired() {
  reset()
  error.value = '接入码已过期，请重新生成。'
}
async function copyCode() {
  if (!ticket.value || Date.parse(ticket.value.expires_at) <= Date.now()) return expired()
  try {
    await navigator.clipboard.writeText(ticket.value.code)
    notice('接入码已复制，请仅在目标中继的安装提示中粘贴')
  } catch {
    manual.value?.select()
    notice('请手动复制选中的接入码', true)
  }
}
async function generate(action: 'relay-profile' | 'relay-code') {
  if (ui.busy || !allowed) return
  reset()
  if (!Number.isInteger(port.value) || port.value < 1024 || port.value > 65535 || port.value === 21111) {
    error.value = errors.invalid_relay_port
    return
  }
  const current = revision
  ui.busy = true
  try {
    const response = await call<Ticket | Profile>(action, 'POST', {
      endpoint: props.endpoint,
      listen_port: port.value,
      ...(ui.owner && ui.settings?.relay_update && managed.value ? { managed: true } : {}),
    })
    if (current !== revision || !ui.auth) return
    if (action === 'relay-code' && 'code' in response && /^[a-f0-9]{64}$/.test(response.code)) {
      const remaining = Date.parse(response.expires_at) - Date.now()
      if (!Number.isFinite(remaining) || remaining <= 0) return expired()
      ticket.value = response
      expiry = window.setTimeout(expired, Math.min(600000, remaining))
    } else if (action === 'relay-profile' && 'local_relay' in response && response.role === 'relay' &&
      /^relay[1-8]$/.test(response.local_relay) &&
      response.relays?.some((r) => r.id === response.local_relay && r.endpoint === props.endpoint)) {
      const file = new Blob([JSON.stringify(response, null, 2) + '\n'], { type: 'application/json' })
      const a = document.createElement('a')
      a.href = URL.createObjectURL(file)
      a.download = 'relay-' + response.local_relay + '.json'
      try {
        a.click()
        downloaded.value = a.download
      } finally {
        window.setTimeout(() => URL.revokeObjectURL(a.href), 1000)
      }
    } else error.value = '未收到匹配该中继的部署信息，请刷新重试。'
  } catch (e) {
    error.value = (e as Error).message
  } finally {
    ui.busy = false
  }
}
</script>

<template>
  <section class="installer stack" @keydown.esc.stop="!ui.busy && emit('dismiss')">
    <template v-if="ui.owner && ui.settings?.relay_update">
      <label class="row">
        <input type="checkbox" v-model="managed" :disabled="ui.busy" data-testid="relay-managed" />
        加入面板统一更新
      </label>
      <small v-if="managed">
        需要新版中继安装器。请在 24 小时内完成首次连接，连接成功后旧的更新凭据即失效。
        已安装的中继可下载新配置，在目标机运行新版 <code>bash /root/install-relay.sh --update</code> 导入。
      </small>
      <small v-else>仅生成兼容旧安装器的中继配置，不接入更新管理。</small>
    </template>
    <div class="row flow">
      <label class="row">
        内部端口
        <input type="number" v-model.number="port" min="1024" max="65535" :disabled="ui.busy" required />
      </label>
      <div class="spacer" />
      <button class="btn" :disabled="ui.busy || !allowed" @click="generate('relay-profile')">
        <Download />下载配置
      </button>
      <button class="btn primary" :disabled="ui.busy || !allowed" @click="generate('relay-code')">
        <KeyRound />{{ ticket ? '重新生成接入码' : '生成接入码' }}
      </button>
    </div>
    <p v-if="!allowed" class="danger">请通过 HTTPS 或本机 SSH 隧道访问管理端后再部署中继。</p>
    <p v-else>
      将 {{ endpoint }} 的 TCP 和 UDP 映射到此内部端口。在目标机器运行
      <code>bash /root/install-relay.sh</code>，选择配置文件或接入码。两者都请妥善保管，勿发给玩家。
    </p>
    <p v-if="downloaded">
      将 {{ downloaded }} 通过 SFTP 上传到该中继的 /root/，执行
      <code>chmod 600 /root/{{ downloaded }}</code>，在安装向导中选择此文件。
    </p>
    <template v-if="ticket">
      <div class="row">
        <input
          readonly :value="ticket.code" ref="manual" aria-label="一次性接入码" autocomplete="off"
          spellcheck="false" @focus="manual?.select()"
        />
        <button class="btn" @click="copyCode"><Copy />复制接入码</button>
        <button class="link" @click="reset">隐藏</button>
      </div>
      <small>
        请在安装向导填写
        {{ deviceOrigin(ticket.device_url || '') || '外部 HTTPS 设备接入地址' }}，
        使用自签证书和 IPv4 时，在 0.11.1 及以上向导中粘贴管理机终端的 SHA-256 指纹，再输入接入码。此码仅可使用一次，{{ new Date(ticket.expires_at).toLocaleTimeString('zh-CN', { hour12: false }) }}
        到期。重新生成或修改节点列表会使旧码失效。
      </small>
    </template>
    <p v-if="error" role="alert" class="danger">{{ error }}</p>
  </section>
</template>

<style scoped>
.installer {
  background: var(--sub);
  padding: 18px;
  margin-top: 14px;
  border: 1px solid var(--line);
  border-radius: 12px;
  gap: 14px;
}
.installer p { font-size: 13px; }
.installer label.row { display: flex; }
.installer input[type=checkbox] { width: 17px; height: 17px; flex-shrink: 0; margin: 0; }
.installer input[type=number] { width: 112px; margin: 0; }
.installer input[readonly], code { font-family: Consolas, monospace; }
code { color: var(--pale); overflow-wrap: anywhere; }
@media (max-width: 660px) {
  .installer { padding: 12px; }
  .installer label.row, .installer input[readonly] { width: 100%; }
  .installer .row { flex-wrap: wrap; }
  .installer .btn { padding: 0 9px; }
  .installer .spacer { display: none; }
}
</style>
