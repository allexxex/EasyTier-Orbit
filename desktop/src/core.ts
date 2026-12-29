import { computed, onUnmounted, reactive, ref } from 'vue'
import { invoke } from '@tauri-apps/api/core'
import { demo, message, reason } from './api'

type CoreStatus = 'ready' | 'missing' | 'invalid' | 'unknown'
type SetupTask = 'check' | 'import' | 'link' | 'download'
export type Change = 'download' | 'select' | 'rollback' | 'import' | 'remove'
export type Kernel = { id: string; version: string; custom: boolean; digest: string }
export type Release = { version: string; digest: string; size: number; compatible: boolean }
type Status = {
  status: CoreStatus
  active: string | null
  previous: string | null
  installed: Kernel[]
  rollback: boolean
}
type Preview = { id: string; hashes: string[] }
const labels = { ready: '已就绪', missing: '未导入', invalid: '文件异常', unknown: '待检查' }
const errors: Record<string, string> = {
  core_busy: '内核正在使用或处理中，请稍后重试。',
  core_connected: '请先断开所有服务器再切换内核。',
  core_incompatible: '此版本暂不支持，请选择其他版本。',
  core_limit: '内核缓存已达 32 个版本的上限，请先移除不用的版本。',
  core_protected: '该版本受保护或状态已变化，请核对当前版本和上一版本。',
  core_catalog: '暂时无法读取官方版本，请稍后重试。',
  core_rollback: '新内核未能正常启动，已自动回退。请检查当前版本。',
  core_custom_changed: '文件已更改，请重新选择并核对摘要。',
  core_integrity: '内核校验未通过，请检查本地文件或重新下载。',
}
const preference = 'orbit.core.auto'
const lastCheck = 'orbit.core.checked'
const autoApplyPreference = 'orbit.core.auto.apply'
const interval = 24 * 60 * 60 * 1000
const semver = /^\d{1,8}\.\d{1,8}\.\d{1,8}$/
const hash = /^[a-f0-9]{64}$/i
const explain = (error: unknown) => errors[reason(error)] || message(error)
function newer(candidate: string, base: string) {
  const currentBase = base.split('-')[0]
  if (!semver.test(candidate) || !semver.test(currentBase)) return false
  const current = currentBase.split('.').map(Number)
  for (const [i, part] of candidate.split('.').entries()) {
    const n = Number(part)
    if (n !== current[i]) return n > current[i]
  }
  return false
}

export function useCore() {
  const state = ref<CoreStatus>(demo ? 'ready' : 'unknown')
  const task = ref<SetupTask | 'preview' | 'cancel' | 'change'>()
  const error = ref('')
  const label = computed(() => (task.value === 'check' ? '检查中' : labels[state.value]))
  const needed = computed(() => state.value !== 'ready')
  const inventory = ref<Status>()
  const installed = computed(() => inventory.value?.installed ?? [])
  const active = computed(() => installed.value.find((k) => k.id === inventory.value?.active))
  const previous = computed(() => installed.value.find((k) => k.id === inventory.value?.previous))
  const version = computed(() =>
    active.value?.custom
      ? 'custom'
      : active.value?.version || (state.value === 'ready' && !inventory.value ? '2.7.2' : ''),
  )
  const lastRollback = ref(false)
  const automatic = ref(false)
  const autoApply = ref(false)
  let lastAutoAttempt = ''
  const checking = ref(false)
  const catalog = ref<Release[]>()
  const catalogError = ref('')
  const newest = ref('')
  const checked = ref(0)
  const updateAvailable = computed(() => (newer(newest.value, version.value) ? newest.value : ''))
  const preview = ref<Preview>()
  const busy = computed(() => !!task.value || checking.value)
  let previewGeneration = 0
  let sequence = 0
  let readOnly = demo
  let timer: number | undefined
  let disposed = false

  function apply(data: Status | CoreStatus) {
    const status = typeof data === 'string' ? data : data?.status
    if (!Object.prototype.hasOwnProperty.call(labels, status)) throw Error('core_check')
    if (typeof data !== 'string' && !Array.isArray(data.installed)) throw Error('core_check')
    inventory.value = typeof data === 'string' ? undefined : data
    lastRollback.value = typeof data === 'object' && data.rollback
    state.value = status
  }
  async function refresh() {
    const ticket = ++sequence
    const data = await invoke<Status | CoreStatus>('core_status')
    if (ticket === sequence) apply(data)
  }
  async function recover(key: string) {
    try {
      await refresh()
    } catch {
      state.value = 'unknown'
      inventory.value = undefined
    }
    if (key === 'core_rollback') lastRollback.value = true
  }
  function failed(key: string) {
    if (key === 'core_rollback') {
      lastRollback.value = true
      void recover(key)
    } else if (key === 'core_missing' || key === 'core_integrity') {
      state.value = key === 'core_missing' ? 'missing' : 'invalid'
      error.value = ''
    }
  }
  async function perform(action: SetupTask) {
    if (demo || task.value || (readOnly && action !== 'check')) return
    task.value = action
    error.value = ''
    try {
      if (action === 'link') return await invoke<void>('core_release')
      if (action !== 'check') {
        // Folder paths, download locations and verification stay in Rust.
        const result = await invoke<CoreStatus | null>(
          action === 'download' ? 'download_core' : 'import_core',
        )
        if (result === null && action === 'import') return
        if (result !== 'ready') throw Error('core_check')
      }
      await refresh()
    } catch (e) {
      if (action === 'check') {
        state.value = 'unknown'
        inventory.value = undefined
      }
      if (reason(e) === 'core_exists') state.value = 'invalid'
      error.value =
        action === 'import' && reason(e) === 'core_integrity'
          ? '所选文件与官方 2.7.2 不符。请核对版本和系统架构后重新选择。'
          : explain(e)
    } finally {
      task.value = undefined
    }
  }

  // A local timestamp throttles automatic queries across restarts. Neither
  // release metadata nor file paths, custom digests or preview IDs are saved.
  async function checkVersions() {
    if (readOnly || busy.value || preview.value || disposed) return
    checking.value = true
    catalogError.value = ''
    checked.value = Date.now()
    try {
      try {
        localStorage.setItem(lastCheck, String(checked.value))
      } catch {
        /* session only */
      }
      const data = await invoke<Release[]>('core_versions', { action: 'list', id: '' })
      if (
        !Array.isArray(data) ||
        data.some(
          (r) =>
            !semver.test(r.version) ||
            !hash.test(r.digest) ||
            !Number.isSafeInteger(r.size) ||
            r.size <= 0 ||
            typeof r.compatible !== 'boolean',
        )
      )
        throw Error('core_catalog')
      catalog.value = data
      newest.value = data.find((r) => r.compatible)?.version ?? ''
    } catch (e) {
      catalog.value = undefined
      newest.value = ''
      catalogError.value = explain(e)
    } finally {
      checking.value = false
    }
    if (autoApply.value) void tryAutomatic()
  }
  async function tryAutomatic() {
    const wanted = updateAvailable.value
    if (!autoApply.value || readOnly || busy.value || preview.value || disposed || !wanted || !newer(wanted, '2.7.2') || active.value?.custom || state.value !== 'ready' || lastAutoAttempt === wanted) return
    if (onDisk(wanted)) return // Existing, manually cached versions are never selected silently.
    task.value = 'change'
    lastAutoAttempt = wanted
    try {
      // Native code refuses a connected or connecting server both before and after download.
      apply(await invoke<Status>('core_versions', { action: 'auto_download', id: wanted }))
      error.value = ''
    } catch (e) {
      if (reason(e) === 'core_connected' || reason(e) === 'core_busy') { lastAutoAttempt = ''; return }
      await recover(reason(e)); error.value = explain(e)
    } finally { task.value = undefined }
  }
  function schedule() {
    if (timer !== undefined) window.clearTimeout(timer)
    if (!automatic.value || readOnly || disposed) return
    const age = Date.now() - checked.value
    const due = age >= interval || age < 0
    if (due && !busy.value && !preview.value) { lastAutoAttempt = ''; void checkVersions() }
    else if (autoApply.value && !busy.value) void tryAutomatic()
    const next = checked.value + interval - Date.now()
    const delay = next > 0 && next <= interval ? next : 60_000
    timer = window.setTimeout(schedule, autoApply.value ? Math.min(delay, 60_000) : delay)
  }
  function startChecks(installedEdition: boolean) {
    readOnly = installedEdition || demo
    automatic.value = false
    autoApply.value = false
    if (!readOnly) {
      try {
        const saved = Number(localStorage.getItem(lastCheck))
        checked.value = Number.isSafeInteger(saved) && saved > 0 && saved <= Date.now() ? saved : 0
        automatic.value = localStorage.getItem(preference) === 'on'
        autoApply.value = automatic.value && localStorage.getItem(autoApplyPreference) === 'on'
      } catch {
        /* No saved consent. */
      }
    }
    schedule()
  }
  function toggleAuto() {
    if (readOnly || busy.value) return
    try {
      localStorage.setItem(preference, automatic.value ? 'off' : 'on')
      automatic.value = !automatic.value
      if (!automatic.value) { autoApply.value = false; localStorage.setItem(autoApplyPreference, 'off') }
      schedule()
    } catch {
      error.value = '无法保存自动检查偏好。'
    }
  }
  function toggleAutoApply() {
    if (readOnly || busy.value) return
    try {
      const enable = !autoApply.value
      localStorage.setItem(autoApplyPreference, enable ? 'on' : 'off')
      if (enable) { localStorage.setItem(preference, 'on'); automatic.value = true; lastAutoAttempt = '' }
      autoApply.value = enable; schedule()
    } catch { error.value = '无法保存自动更新偏好。' }
  }
  onUnmounted(() => {
    disposed = true
    if (timer !== undefined) window.clearTimeout(timer)
  })

  async function cancelPreview() {
    ++previewGeneration
    const pending = preview.value
    preview.value = undefined
    if (!pending || task.value === 'change') return
    task.value = 'cancel'
    try {
      await invoke('core_versions', { action: 'cancel', id: pending.id })
    } catch {
      /* A cancelled ID can never be submitted from the UI. */
    } finally {
      task.value = undefined
    }
  }
  async function pickCustom() {
    if (readOnly || busy.value || preview.value) return
    error.value = ''
    task.value = 'preview'
    const generation = ++previewGeneration
    try {
      const data = await invoke<Preview | null>('core_versions', { action: 'preview', id: '' })
      if (!data) return
      if (!data.id || data.hashes?.length !== 3 || data.hashes.some((h) => !hash.test(h)))
        throw Error('core_integrity')
      preview.value = data
      if (generation !== previewGeneration || disposed) await cancelPreview()
    } catch (e) {
      error.value = explain(e)
    } finally {
      task.value = undefined
    }
  }
  function canRemove(k: Kernel) {
    return k.id !== 'builtin' && k.id !== 'bundled' && k.id !== inventory.value?.active && k.id !== inventory.value?.previous
  }
  // A retained index entry does not establish that its files still verify.
  const needsRepair = computed(() => state.value === 'invalid' && !active.value)
  const cached = (version: string) =>
    installed.value.some((k) => !k.custom && k.version === version)
  const onDisk = (version: string) => !needsRepair.value && cached(version)
  async function change(action: Change, id: string) {
    if (readOnly || busy.value || (action === 'import' && preview.value?.id !== id)) return false
    if (action === 'download' && (onDisk(id) || !catalog.value?.some((r) => r.compatible && r.version === id)))
      return false
    if (action === 'select' && !installed.value.some((k) => k.id === id)) return false
    if (action === 'rollback' && previous.value?.id !== id) return false
    if (action === 'remove' && !installed.value.some((k) => k.id === id && canRemove(k))) return false
    task.value = 'change'
    error.value = ''
    preview.value = undefined
    ++sequence
    try {
      apply(await invoke<Status>('core_versions', { action, id }))
      return true
    } catch (e) {
      await recover(reason(e))
      error.value = explain(e)
      return false
    } finally {
      task.value = undefined
    }
  }

  return reactive({
    state,
    task,
    label,
    error,
    needed,
    failed,
    perform,
    version,
    active,
    previous,
    installed,
    lastRollback,
    updateAvailable,
    catalog,
    catalogError,
    checking,
    checkVersions,
    automatic,
    startChecks,
    toggleAuto,
    autoApply,
    toggleAutoApply,
    preview,
    pickCustom,
    cancelPreview,
    canRemove,
    needsRepair,
    cached,
    onDisk,
    change,
    busy,
  })
}
