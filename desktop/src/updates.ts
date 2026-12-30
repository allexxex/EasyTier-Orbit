import { onMounted, onUnmounted, ref, reactive } from 'vue'
import { demo, update, message, reason, type UpdateAction, type UpdateStatus, type UpdateChannel } from './api'

const preference = 'orbit.update.auto'
const checkPreference = 'orbit.update.check'
const installPreference = 'orbit.update.install'
const channelPreference = 'orbit.update.channel'

export function useUpdates(idle: () => boolean) {
  const state = ref<UpdateStatus>()
  const busy = ref<UpdateAction>()
  const automatic = ref(false)
  const autoCheck = ref(false)
  const autoInstall = ref(false)
  const channel = ref<UpdateChannel>('stable')
  const checked = ref(false)
  const error = ref('')
  const launched = ref(false)
  const waiting = ref(false)
  let timer: number | undefined
  let retry: number | undefined
  let failed = ''
  let disposed = false

  async function perform(action: UpdateAction, background = false) {
    if (disposed || busy.value || launched.value || (action === 'install' && !state.value?.ready)) return
    busy.value = action
    error.value = ''
    try {
      state.value = await update(action, channel.value)
      if (action === 'install') launched.value = true
      if (action === 'check') {
        checked.value = true
        if (background && automatic.value && state.value.version && !state.value.ready) {
          busy.value = 'download'
          state.value = await update('download', channel.value)
        }
      }
    } catch (e) {
      if (background && action === 'install' && ['update_connected', 'update_busy'].includes(reason(e))) {
        waiting.value = true
        return
      }
      if (action === 'install') failed = state.value?.version ?? ''
      error.value = message(e)
      if (action !== 'status') {
        try {
          state.value = await update('status', channel.value)
        } catch {
          state.value = undefined
        }
      }
    } finally {
      busy.value = undefined
    }
    if (background && action !== 'install') tryInstall()
  }

  function tryInstall() {
    waiting.value = false
    if (disposed || launched.value || busy.value || !autoInstall.value || !state.value?.github ||
        !state.value.ready || !state.value.version || failed === state.value.version) return
    if (!idle()) {
      waiting.value = true
      return
    }
    void perform('install', true)
  }

  function backgroundCheck() {
    if (autoCheck.value && state.value?.configured) void perform('check', true)
  }

  function toggle(setting: 'check' | 'download' | 'install' = 'download') {
    if (!state.value?.configured || busy.value || launched.value) return
    if (setting === 'install' && !state.value.github) return
    const apply = setting === 'install' ? !autoInstall.value : autoInstall.value
    const download = setting === 'download' ? !automatic.value : automatic.value || apply
    const check = setting === 'check' ? !autoCheck.value : autoCheck.value || download
    try {
      if (!demo) {
        // Store the strongest opt-in last. A partial write cannot opt in a
        // check-only user to applying a release without explicit consent.
        localStorage.setItem(installPreference, 'off')
        localStorage.setItem(checkPreference, check ? 'on' : 'off')
        localStorage.setItem(preference, check && download ? 'on' : 'off')
        if (apply && check && download) localStorage.setItem(installPreference, 'on')
      }
      autoCheck.value = check
      automatic.value = check && download
      autoInstall.value = automatic.value && apply
      waiting.value = false
      failed = ''
      if (autoCheck.value) backgroundCheck()
    } catch {
      error.value = '无法保存更新偏好。'
    }
  }

  async function changeChannel(value: string) {
    if (!state.value?.github || busy.value || launched.value || !['stable', 'preview'].includes(value)) return
    try {
      if (!demo) localStorage.setItem(channelPreference, value)
      channel.value = value as UpdateChannel
      checked.value = false
      waiting.value = false
      failed = ''
      await perform('status')
      backgroundCheck()
    } catch {
      error.value = '无法保存更新通道。'
    }
  }

  onMounted(async () => {
    timer = window.setInterval(backgroundCheck, 6 * 60 * 60 * 1000)
    retry = window.setInterval(tryInstall, 60 * 1000)
    try {
      if (!demo && localStorage.getItem(channelPreference) === 'preview') channel.value = 'preview'
    } catch { /* No saved preference. */ }
    await perform('status')
    if (!state.value?.configured || demo || disposed) return
    try {
      automatic.value = localStorage.getItem(preference) === 'on'
      autoCheck.value = automatic.value || localStorage.getItem(checkPreference) === 'on'
      autoInstall.value = !!state.value.github && automatic.value && localStorage.getItem(installPreference) === 'on'
    } catch {
      return
    }
    backgroundCheck()
  })
  onUnmounted(() => {
    disposed = true
    window.clearInterval(timer)
    window.clearInterval(retry)
  })
  return reactive({ state, busy, automatic, autoCheck, autoInstall, channel, checked, error, launched, waiting, perform, toggle, changeChannel })
}
