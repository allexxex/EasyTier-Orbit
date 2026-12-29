import { computed, onMounted, onUnmounted, watch, type Ref } from 'vue'
import { invoke } from '@tauri-apps/api/core'
import { listen } from '@tauri-apps/api/event'
import { demo } from './api'
import { connected, type Server } from './servers'

export function useTray(
  servers: Server[],
  active: Ref<Server>,
  pick: (s: Server) => void,
  stop: (s: Server) => void,
) {
  if (demo) return
  const rows = computed(() =>
    servers.map((s) => ({
      label: s.name,
      current: active.value === s,
      active: s.active,
      state: s.resumePending
        ? 'waiting'
        : s.stale
          ? 'retry'
          : s.data?.status === 'blocked'
            ? 'blocked'
            : connected(s)
              ? 'online'
              : s.pending
                ? 'pending'
                : s.device
                  ? 'idle'
                  : 'admin',
    })),
  )
  // Profile changes invalidate old menu items, without passing origins to the tray.
  let generation = 0,
    published = 0,
    disposed = false,
    publishing = false
  let snapshot: { server: Server; device: string }[] = []
  let unlisten: (() => void) | undefined
  let unwatch: (() => void) | undefined
  async function publish() {
    if (publishing) return
    publishing = true
    try {
      while (!disposed && generation !== published) {
        const revision = generation
        const next = servers.map((server) => ({ server, device: server.device }))
        await invoke('tray_profiles', { generation: revision, rows: rows.value })
        published = revision
        snapshot = next
      }
    } catch {
      /* A closing window or a test host may have no native tray. */
    } finally {
      publishing = false
    }
  }
  onMounted(async () => {
    try {
      unlisten = await listen<[string, number, number]>(
        'tray-target',
        ({ payload: [action, revision, index] }) => {
          const entry = snapshot[index]
          if (
            disposed ||
            revision !== published ||
            revision !== generation ||
            !entry ||
            entry.server !== servers[index] ||
            entry.device !== entry.server.device
          )
            return
          if (action === 'pick') pick(entry.server)
          if (action === 'stop' && entry.server.active && !entry.server.pending) stop(entry.server)
        },
      )
      if (disposed) return unlisten()
      unwatch = watch(
        () => JSON.stringify([rows.value, servers.map((s) => [s.device, s.admin])]),
        () => {
          generation++
          void publish()
        },
        { immediate: true },
      )
    } catch {
      /* Keep the main window usable if the platform has no tray. */
    }
  })
  onUnmounted(() => {
    disposed = true
    unwatch?.()
    unlisten?.()
  })
}
