import { computed, shallowRef, watch, type Ref } from 'vue'
import type { ServiceMode } from './api'
import type { Server } from './servers'

export const version = '0.11.10'
export const statuses = {
  idle: ['未连接', '在服务器列表选择连接。'],
  admin: ['仅管理', '未设置设备接入地址。'],
  pending: ['等待报到或分配', '请完成报到，或等待管理员分配房间。'],
  auth: ['认证未通过', '检查报到密码或设备凭据。'],
  blocked: ['设备已受限', '请联系管理员检查白名单。'],
  offline: ['接入服务不可达', '检查网络及设备接入地址。'],
  core: ['内核异常', '检查内核文件及运行权限。'],
  service: ['后台服务异常', '请到设置中检查服务模式。'],
  config: ['配置不兼容', '核对服务端版本和设备接入地址。'],
  relay_slow: ['链路延迟偏高', '最佳活动链路的平均 RTT 已达到 100 ms。'],
  relay_unknown: ['暂无链路测量', '已连接，服务端暂无可用的链路 RTT。'],
  room_offline: ['房间连接异常', '检查虚拟网卡、地址分配和中继状态。'],
  network_conflict: ['房间网络冲突', '冲突房间已暂停，请在房间列表查看原因。'],
  network_unverified: ['待核实本机网络', '部分房间暂缓连接，请运行一键自检。'],
  starting: ['连接中', '等待内核和房间配置就绪。'],
  connected: ['连接正常', '设备已连接。'],
} as const
type State = keyof typeof statuses
export type Fault = Extract<State, 'offline' | 'auth' | 'service' | 'core' | 'config'>
export const sampleLimit = 30
export const formatLatency = (ms: number | null) =>
  ms == null ? '—' : ms < 1 ? '< 1 ms' : ms + ' ms'
export type HealthEvent = { state: State; at: number; time: string }
type Observation = {
  server: Server
  state: State
  latency_ms: number | null
  samples: (number | null)[]
  events: HealthEvent[]
}

export function fault(key: string): Fault | null {
  if (['invalid_registration_password', 'unauthorized', 'credential_store'].includes(key))
    return 'auth'
  if (key === 'offline' || key === 'server_error') return 'offline'
  if (key.startsWith('service_')) return 'service'
  if (key.startsWith('core_') || key === 'ip_gateway') return 'core'
  if (key.startsWith('certificate_') ||
      ['wrong_device_server', 'invalid_response', 'config_origin_mismatch'].includes(key)) return 'config'
  return null
}

function assess(s: Server): { state: State; latency_ms: number | null } {
  const unavailable = (state: State) => ({ state, latency_ms: null })
  if (s.fault) return unavailable(s.fault)
  if (s.data?.status === 'blocked') return unavailable('blocked')
  if (s.replaceInvalid) return unavailable('auth')
  if (s.wantPass) return unavailable('pending')
  if (!s.device && s.admin) return unavailable('admin')
  if (!s.active) return unavailable(s.pending ? 'starting' : 'idle')
  if (s.stale || !s.data) return unavailable('starting')
  if (s.data.status === 'pending') return unavailable('pending')
  const enabled = s.data.rooms.filter((r) => (r.enabled || r.legacy_paused) && r.room_enabled)
  if (!enabled.length) return unavailable('idle')
  if (enabled.some((r) => r.status === 'network_conflict')) return unavailable('network_conflict')
  if (enabled.some((r) => r.status === 'network_unverified')) return unavailable('network_unverified')
  if (enabled.some((r) => r.status === 'offline' || r.status === 'ip_mismatch'))
    return unavailable('room_offline')
  if (enabled.some((r) => r.status !== 'running')) return unavailable('starting')
  // Missing telemetry is not proof of a failed relay. Never guess a route.
  let maximum = 0
  let unknown = false
  for (const r of enabled) {
    const ms = r.latency_ms
    if (ms == null || !Number.isFinite(ms) || ms < 0 || ms > 60000) unknown = true
    else maximum = Math.max(maximum, ms)
  }
  if (maximum < 100 && unknown) return unavailable('relay_unknown')
  return { state: maximum >= 100 ? 'relay_slow' : 'connected', latency_ms: Math.round(maximum) }
}

export function health(
  servers: Server[],
  current: Ref<Server>,
  mode: Ref<ServiceMode | undefined>,
  coreVersion: () => string = () => '',
) {
  const updates = computed(() => {
    const all = [...servers]
    if (!all.includes(current.value) && current.value.fault && all.length < 12)
      all.push(current.value)
    return all.map((server) => ({
      server,
      endpoint: server.device || server.admin,
      snapshot: server.data,
      ...assess(server),
    }))
  })
  const observed = shallowRef<Observation[]>([])
  watch(
    updates,
    (values, previous) => {
      observed.value = values.map(({ server, endpoint, snapshot, state, latency_ms }) => {
        // A profile can be edited in place. Never carry measurements across endpoints.
        const index =
          previous?.findIndex((v) => v.server === server && v.endpoint === endpoint) ?? -1
        const last = observed.value[index]
        let events = last?.events ?? []
        if (last?.state !== state) {
          const time = new Date().toTimeString().slice(0, 8)
          events = [{ state, at: performance.now(), time }, ...events].slice(0, 12)
        }
        let samples = last?.samples ?? []
        // A completed refresh replaces the snapshot, even when its latency is unchanged.
        // Another server refreshing (or just opening this panel) must not add a sample.
        const fresh = snapshot && snapshot !== previous?.[index]?.snapshot
        const gap = latency_ms == null && samples.at(-1) != null
        if (fresh || gap) samples = [...samples, latency_ms].slice(-sampleLimit)
        return { server, state, latency_ms, samples, events }
      })
    },
    { immediate: true },
  )
  const service = computed(() => {
    const m = mode.value
    return !m || m.recovering
      ? 'unknown'
      : !m.installed
        ? 'portable'
        : !m.enabled
          ? 'off'
          : m.running
            ? 'running'
            : 'stopped'
  })
  function report() {
    const now = performance.now()
    // Explicit allowlist. Don't spread profiles, snapshots, or backend errors.
    return JSON.stringify({
      version,
      core: coreVersion() || 'unknown',
      service: service.value,
      servers: observed.value.map(({ state, latency_ms, events }) => ({
        state,
        latency_ms,
        events: events.map(({ state, at }) => ({
          state,
          age_s: Math.min(86400, Math.max(0, Math.floor((now - at) / 1000))),
        })),
      })),
    })
  }
  return { observed, service, report }
}
