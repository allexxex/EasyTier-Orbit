<script setup lang="ts">
import { onBeforeUnmount, onMounted, ref } from 'vue'
import { KeyRound, Pencil } from '@lucide/vue'
import { changeAdminPassword, ui } from './store'
import { errors } from './model'

const editing = ref(false)
const failure = ref('')
const form = ref<HTMLFormElement>()
const allowed = window.isSecureContext || ['localhost', '127.0.0.1', '[::1]'].includes(location.hostname)
function dismiss() {
  form.value?.reset()
  editing.value = false
  failure.value = ''
}
onMounted(() => window.addEventListener('pagehide', dismiss))
onBeforeUnmount(() => {
  dismiss()
  window.removeEventListener('pagehide', dismiss)
})
async function change() {
  if (!allowed || !form.value || ui.busy) return
  const data = new FormData(form.value)
  const current = String(data.get('current') || '')
  const next = String(data.get('next') || '')
  const bytes = new TextEncoder().encode(next).length
  if (!next.trim() || bytes < 12 || bytes > 72 || current === next) {
    failure.value = errors.invalid_admin_password
    return
  }
  if (data.get('confirmation') !== next) {
    failure.value = '两次输入的新密码不一致。'
    return
  }
  // Avoid retaining credentials in reactive state, even on a failed request.
  form.value.reset()
  failure.value = ''
  try {
    await changeAdminPassword(current, next)
  } catch (e) {
    failure.value = (e as Error).message
  }
}
</script>

<template>
  <section class="panel pad stack">
    <div class="row flow">
      <h2><KeyRound />管理员密码</h2>
      <div class="spacer" />
      <button v-if="allowed && !editing" class="link" :disabled="ui.busy" @click="editing = true">
        <Pencil />修改管理员密码
      </button>
    </div>
    <p v-if="!allowed" class="danger">请使用 HTTPS 或本机 SSH 隧道修改密码。</p>
    <form
      v-if="editing"
      ref="form"
      class="stack"
      @submit.prevent="change"
      @keydown.esc="!ui.busy && dismiss()"
      @input="failure = ''"
    >
      <label>
        当前管理员密码
        <input type="password" name="current" required autocomplete="current-password" :disabled="ui.busy" />
      </label>
      <label>
        新管理员密码
        <input type="password" name="next" required autocomplete="new-password" :disabled="ui.busy" />
      </label>
      <label>
        确认新密码
        <input type="password" name="confirmation" required autocomplete="new-password" :disabled="ui.busy" />
      </label>
      <small>新密码需 12 到 72 个 UTF-8 字节。{{ ui.owner ? '保存后所有管理会话和未使用的中继接入码失效。' : '保存后仅该设备的管理会话失效。' }} 设备报到密码不变。</small>
      <p v-if="failure" role="alert" class="danger">{{ failure }}</p>
      <div class="row flow">
        <button class="btn primary" :disabled="ui.busy">保存并重新登录</button>
        <button type="button" class="btn" :disabled="ui.busy" @click="dismiss">取消</button>
      </div>
    </form>
  </section>
</template>
