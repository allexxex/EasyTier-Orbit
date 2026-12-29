import { computed, reactive, ref } from 'vue'
import { invoke } from '@tauri-apps/api/core'
import { demo, message, reason } from './api'

type CoreStatus = 'ready' | 'missing' | 'invalid' | 'unknown'
type Task = 'check' | 'import' | 'link' | 'download'
const labels = { ready: '已就绪', missing: '未导入', invalid: '文件异常', unknown: '待检查' }

export function useCore() {
  const state = ref<CoreStatus>(demo ? 'ready' : 'unknown')
  const task = ref<Task>()
  const error = ref('')
  const label = computed(() => (task.value === 'check' ? '检查中' : labels[state.value]))
  const needed = computed(() => state.value !== 'ready')

  function failed(key: string) {
    if (key === 'core_missing' || key === 'core_integrity') {
      state.value = key === 'core_missing' ? 'missing' : 'invalid'
      error.value = ''
    }
  }

  async function perform(action: Task) {
    if (demo || task.value) return
    task.value = action
    error.value = ''
    try {
      if (action === 'link') return await invoke<void>('core_release')
      // The picker and local paths live entirely in Rust. Cancellation returns null.
      const result = await invoke<CoreStatus | null>(
        action === 'check' ? 'core_status' : action === 'download' ? 'download_core' : 'import_core',
      )
      if (result === null && action === 'import') return
      if (result !== 'ready' && result !== 'missing' && result !== 'invalid')
        throw Error('core_check')
      state.value = result
    } catch (e) {
      if (action === 'check') state.value = 'unknown'
      if (reason(e) === 'core_exists') state.value = 'invalid'
      error.value =
        action === 'import' && reason(e) === 'core_integrity'
          ? '所选文件与官方 2.7.2 不符。请核对版本和系统架构后重新选择。'
          : message(e)
    } finally {
      task.value = undefined
    }
  }
  return reactive({ state, task, label, error, needed, failed, perform })
}
