<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import { Fingerprint, LoaderCircle, ShieldCheck, ShieldAlert } from '@lucide/vue'
import { certificate, message, reason, type Certificate } from './api'

const props = defineProps<{ base: string; admin: boolean; verify: boolean }>()
const emit = defineEmits<{ trusted: []; forgotten: []; close: []; saving: [value: boolean] }>()
const info = ref<Certificate>()
const accepted = ref(false)
const changing = ref(false)
const removing = ref(false)
const changed = ref(false)
const error = ref('')
const groups = computed(() => info.value?.fingerprint.match(/.{8}/g) || [])
let disposed = false
onBeforeUnmount(() => {
  disposed = true
})

onMounted(async () => {
  try {
    const result = await certificate(props.base, props.verify ? 'probe' : 'status')
    if (disposed) return
    if (props.verify && result.trusted) emit('trusted')
    else info.value = result
  } catch (e) {
    error.value = message(e)
    if (reason(e) === 'certificate_changed' && !disposed) {
      changed.value = true
      try {
        info.value = await certificate(props.base, 'status')
      } catch (err) {
        error.value = message(err)
      }
    }
  }
})

async function submit() {
  const current = info.value
  if (!current?.fingerprint || changing.value || (changed.value && !current.trusted)) return
  if (current.trusted && !removing.value) {
    removing.value = true
    accepted.value = false
    return
  }
  if (!accepted.value || (!current.trusted && !props.verify)) return
  changing.value = true
  emit('saving', true)
  error.value = ''
  try {
    const result = await certificate(
      props.base,
      removing.value ? 'forget' : 'trust',
      current.fingerprint,
    )
    if (disposed) return
    if (removing.value && !result.trusted && !result.fingerprint) emit('forgotten')
    else if (!removing.value && result.trusted && result.fingerprint === current.fingerprint)
      emit('trusted')
    else throw Error('invalid_response')
  } catch (e) {
    error.value = message(e)
    accepted.value = false
    if (reason(e) === 'certificate_changed') changed.value = true
  } finally {
    changing.value = false
    emit('saving', false)
  }
}
</script>

<template>
  <section data-testid="server-certificate">
    <h2>
      <ShieldAlert v-if="changed || removing" class="warning" />
      <ShieldCheck v-else-if="info?.trusted" />
      <Fingerprint v-else />
      {{
        removing
          ? '移除证书信任'
          : changed
            ? '服务器证书已变更'
            : verify
              ? '核对服务器证书'
              : '服务器证书'
      }}
    </h2>
    <p class="endpoint">
      {{ admin ? '管理控制台' : '设备接入' }} · <b>{{ base }}</b>
    </p>
    <p v-if="!info && !error" class="checking"><LoaderCircle class="spin" />正在读取证书…</p>
    <template v-if="info?.fingerprint">
      <div class="fingerprint">
        <small>{{ info.trusted ? '已保存的指纹' : '证书指纹' }} · SHA-256</small>
        <code data-testid="fingerprint"
          ><span v-for="(group, i) in groups" :key="i">{{ group }}</span></code
        >
      </div>
      <p class="hint warning" v-if="removing">
        {{
          admin
            ? '将退出此管理地址的登录会话。'
            : '将断开连接并删除此地址的本机设备身份。下次报到需重新加入房间。'
        }}
        仅在确认管理员已更换证书时操作。
      </p>
      <p v-else-if="!info.trusted && !changed" class="hint">
        请与服务器终端（如 Xshell）显示的指纹逐位核对，或向管理员确认。不一致请取消。
        <template v-if="!admin">信任后将使用新的设备身份报到。</template>
      </p>
      <p v-else-if="!changed" class="hint">仅对此 IP 和端口生效。证书变化时，Orbit 会停止连接。</p>
      <label v-if="removing || (!info.trusted && !changed)" class="confirm">
        <input
          type="checkbox"
          v-model="accepted"
          :disabled="changing"
          data-testid="certificate-confirm"
        />
        {{ removing ? '我已了解移除后的影响' : '我已核对全部 64 位指纹，确认一致' }}
      </label>
    </template>
    <p v-else-if="info" class="hint">
      此地址未单独保存指纹。连接时将验证证书，遇到自签证书会提示核对。
    </p>
    <p role="alert" v-if="error">{{ error }}</p>
    <div class="confirm-actions">
      <button class="outline" :disabled="changing" @click="emit('close')">
        {{ info?.fingerprint ? '取消' : '关闭' }}
      </button>
      <button
        v-if="info?.trusted"
        class="primary remove"
        data-testid="certificate-forget"
        :disabled="changing || (removing && !accepted)"
        @click="submit"
      >
        {{ removing ? '确认移除' : '移除信任' }}
      </button>
      <button
        v-else-if="info?.fingerprint && verify && !changed"
        class="primary"
        data-testid="certificate-trust"
        :disabled="!accepted || changing"
        @click="submit"
      >
        <LoaderCircle class="spin" v-if="changing" />信任并继续
      </button>
    </div>
  </section>
</template>

<style scoped>
h2,
.confirm,
.checking {
  display: flex;
  align-items: center;
  gap: 9px;
}
h2 svg {
  width: 23px;
  height: 23px;
  color: var(--blue);
}
.warning {
  color: #bc3b3f;
}
.endpoint {
  overflow-wrap: anywhere;
  user-select: text;
}
.endpoint b {
  color: #404e68;
  font-weight: 500;
}
.checking {
  margin-top: 20px;
}
.fingerprint {
  padding: 12px 16px 15px;
  border-radius: 12px;
  background: var(--light);
  margin-top: 16px;
}
.fingerprint small {
  font-size: 12px;
  color: #566682;
}
code {
  display: grid;
  grid-template-columns: repeat(4, 1fr);
  gap: 7px 9px;
  margin-top: 8px;
  font:
    14px/1.45 Consolas,
    monospace;
  user-select: all;
}
.confirm {
  cursor: pointer;
}
.confirm input {
  width: 16px;
  height: 16px;
  margin: 0;
  accent-color: var(--blue);
}
.confirm input:focus-visible {
  outline: 2px solid #98aaff;
  outline-offset: 3px;
}
@media (max-width: 430px) {
  code {
    grid-template-columns: repeat(2, 1fr);
  }
}
</style>
