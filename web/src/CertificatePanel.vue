<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import { Copy, FileKey2, RefreshCw, ShieldCheck, Upload } from '@lucide/vue'
import { call, notice, ui } from './store'
import { deviceOrigin, errors } from './model'

type Certificate = { bootstrap: boolean; sha256: string; expires_at: string; hosts: string[] }
const certificate = ref<Certificate>()
const loading = ref(false)
const editing = ref(false)
const failure = ref('')
const fingerprint = ref<HTMLElement>()
async function copyFingerprint() {
  const value = certificate.value?.sha256
  if (!value) return
  try {
    await navigator.clipboard.writeText(value)
    notice('证书指纹已复制')
  } catch {
    if (fingerprint.value) {
      window.getSelection()?.selectAllChildren(fingerprint.value)
      notice('请手动复制选中的指纹')
    }
  }
}
const host = ref('')
const chain = ref<HTMLInputElement>()
const key = ref<HTMLInputElement>()
const allowed = window.isSecureContext || ['localhost', '127.0.0.1', '[::1]'].includes(location.hostname)
const expires = computed(() => {
  const date = certificate.value && new Date(certificate.value.expires_at)
  return date && Number.isFinite(date.valueOf()) ? date.toLocaleDateString('zh-CN') : '未知'
})
async function load() {
  if (loading.value || editing.value) return
  loading.value = true
  failure.value = ''
  try {
    certificate.value = await call<Certificate>('tls')
  } catch (e) {
    failure.value = (e as Error).message
  } finally {
    loading.value = false
  }
}
function edit() {
  failure.value = ''
  const url = deviceOrigin(ui.settings?.device_url || '')
  host.value = url ? new URL(url).hostname : ''
  editing.value = true
}
function clearFiles() {
  if (chain.value) chain.value.value = ''
  if (key.value) key.value.value = ''
}
function dismiss() {
  clearFiles()
  editing.value = false
  failure.value = ''
}
onMounted(() => {
  void load()
  window.addEventListener('pagehide', dismiss)
})
onBeforeUnmount(() => {
  dismiss()
  window.removeEventListener('pagehide', dismiss)
})
async function upload() {
  if (ui.busy || !allowed || !editing.value) return
  const name = host.value.trim()
  if (!name || /[/:@?#\\\s]/.test(name)) {
    failure.value = errors.invalid_tls_host
    return
  }
  const cert = chain.value?.files?.[0]
  const secret = key.value?.files?.[0]
  clearFiles()
  if (!cert?.size || !secret?.size || cert.size > 48 * 1024 || secret.size > 48 * 1024) {
    failure.value = '请选择两个非空 PEM 文件，单个文件最大 48 KiB。'
    return
  }
  ui.busy = true
  failure.value = ''
  try {
    // Read only at the user's request. PEM contents never enter reactive or persistent state.
    const pair = await Promise.all([cert.text(), secret.text()]).catch(() => null)
    if (!editing.value || !ui.auth) return
    if (!pair) {
      failure.value = '读取证书文件失败，请重新选择。'
      return
    }
    certificate.value = await call<Certificate>('tls', 'POST', {
      host: name,
      cert_pem: pair[0],
      key_pem: pair[1],
    })
    dismiss()
    notice('证书已更新，预计 3 秒内生效')
  } catch (e) {
    failure.value = (e as Error).message
  } finally {
    ui.busy = false
  }
}
</script>

<template>
  <section class="panel pad stack tls" data-testid="tls-panel">
    <div class="row flow">
      <h2><ShieldCheck />TLS 证书</h2>
      <div class="spacer" />
      <small v-if="certificate" :class="{ accent: !certificate.bootstrap }">
        {{ certificate.bootstrap ? '初始自签' : '已配置' }}
      </small>
      <button class="icon" aria-label="刷新证书状态" :disabled="loading || editing || ui.busy" @click="load">
        <RefreshCw :class="{ spin: loading }" />
      </button>
    </div>
    <template v-if="certificate">
      <template v-if="certificate.bootstrap">
        <p><strong>IP 直连</strong> · 无需域名或上传证书</p>
        <small>在 Orbit 0.11.1 及以上客户端填写 IP 和设备外部端口。首次连接时，核对管理机终端显示的完整指纹后再信任。</small>
      </template>
      <p v-else class="mono">{{ certificate.hosts?.join(' · ') }}</p>
      <div class="row flow">
        <small>到期日 {{ expires }}</small>
        <div class="spacer" />
        <button v-if="!editing && allowed" class="link" :disabled="ui.busy || loading" @click="edit">
          <FileKey2 />{{ certificate.bootstrap ? '上传证书' : '更换证书' }}
        </button>
      </div>
      <div class="fingerprint">
        <div class="row flow">
          <small>SHA-256 指纹</small>
          <div class="spacer" />
          <button class="link" type="button" @click="copyFingerprint"><Copy />复制指纹</button>
        </div>
        <code ref="fingerprint" data-testid="tls-sha256">{{ certificate.sha256 }}</code>
        <small v-if="certificate.bootstrap">更换证书后，已信任旧指纹的设备需要重新核对。</small>
      </div>
    </template>
    <p v-if="!allowed" class="danger">请通过 HTTPS 或本机 SSH 隧道访问管理端后再上传证书。</p>
    <form
      v-if="editing" class="stack"
      @submit.prevent="upload" @keydown.esc="!ui.busy && dismiss()"
    >
      <label>
        设备域名或 IP
        <input v-model="host" required placeholder="不含协议和端口" autocomplete="off" :disabled="ui.busy" />
      </label>
      <label>
        完整证书链
        <input ref="chain" type="file" accept=".pem,.crt,.cer" required :disabled="ui.busy" />
      </label>
      <label>
        未加密私钥
        <input ref="key" type="file" accept=".pem,.key" required :disabled="ui.busy" />
      </label>
      <small>请选择 PEM 文件，每份不超过 48 KiB。管理端与设备端共用该证书，请确认它覆盖两个入口的域名或 IP。更换证书会改变指纹。</small>
      <div class="row flow">
        <button class="btn primary" :disabled="ui.busy"><Upload />校验并应用</button>
        <button type="button" class="btn" :disabled="ui.busy" @click="dismiss">取消</button>
      </div>
    </form>
    <p v-if="failure" class="danger" role="alert">{{ failure }}</p>
  </section>
</template>

<style scoped>
.tls { gap: 13px; }
.fingerprint {
  border-top: 1px solid var(--line);
  padding-top: 12px;
  color: var(--muted);
  font-size: 12px;
}
code {
  display: block;
  margin: 8px 0;
  user-select: all;
  color: var(--pale);
  line-height: 1.6;
  overflow-wrap: anywhere;
}
input[type=file] {
  font-size: 13px;
  padding: 5px 6px;
}
input::file-selector-button {
  background: var(--line);
  color: var(--pale);
  border: none;
  border-radius: 6px;
  padding: 5px 10px;
  margin-right: 12px;
  cursor: pointer;
}
</style>
