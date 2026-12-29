import { onMounted, onUnmounted, ref, reactive } from 'vue'
import { demo, update, message, type UpdateAction, type UpdateStatus } from './api'

const preference = 'orbit.update.auto'
export function useUpdates() {
  const state = ref<UpdateStatus>()
  const busy = ref<UpdateAction>()
  const automatic = ref(false)
  const checked = ref(false)
  const error = ref('')
  const launched = ref(false)
  let timer: number | undefined

  async function perform(action: UpdateAction, background = false) {
    if (busy.value || launched.value || (action === 'install' && !state.value?.ready)) return
    busy.value = action
    error.value = ''
    try {
      state.value = await update(action)
      if (action === 'install') launched.value = true
      if (action === 'check') {
        checked.value = true
        if (background && automatic.value && state.value.version && !state.value.ready) {
          busy.value = 'download'
          state.value = await update('download')
        }
      }
    } catch (e) {
      error.value = message(e)
      if (action !== 'status') {
        try {
          state.value = await update('status')
        } catch {
          state.value = undefined
        }
      }
    } finally {
      busy.value = undefined
    }
  }
  function backgroundCheck() {
    if (automatic.value && state.value?.configured && !state.value.ready) void perform('check', true)
  }
  function toggle() {
    if (!state.value?.configured || busy.value || launched.value) return
    try {
      if (!demo) localStorage.setItem(preference, automatic.value ? 'off' : 'on')
      automatic.value = !automatic.value
      backgroundCheck()
    } catch {
      error.value = '无法保存更新偏好。'
    }
  }
  onMounted(async () => {
    timer = window.setInterval(backgroundCheck, 6 * 60 * 60 * 1000)
    await perform('status')
    if (!state.value?.configured || demo) return
    try {
      automatic.value = localStorage.getItem(preference) === 'on'
    } catch {
      return
    }
    backgroundCheck()
  })
  onUnmounted(() => window.clearInterval(timer))
  return reactive({ state, busy, checked, automatic, error, launched, perform, toggle })
}
