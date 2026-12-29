import { computed, watch, type Ref } from 'vue'
import type { ServiceMode } from './api'
import type { Server } from './servers'

export const version = '0.8.0'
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
  relay_slow: ['中继延迟偏高', '延迟达到 100 ms，可比较不同中继。'],
  relay_unknown: ['暂无中继测量', '已连接，但服务端未返回中继延迟。'],
  room_offline: ['房间连接异常', '检查虚拟网卡、地址分配和中继状态。'],
  starting: ['连接中', '等待内核和房间配置就绪。'],
  connected: ['连接正常', '设备已连接。'],
} as const
type State = keyof typeof statuses
export type Fault = Extract<State, 'offline' | 'auth' | 'service' | 'core' | 'config'>

export function fault(key: string): Fault | null {
  if (['invalid_registration_password', 'unauthorized', 'credential_store'].includes(key))
    return 'auth'
  if (key === 'offline' || key === 'server_error') return 'offline'
  if (key.startsWith('service_')) return 'service'
  if (key.startsWith('core_')) return 'core'
  if (['wrong_device_server', 'invalid_response'].includes(key)) return 'config'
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
  const enabled = s.data.rooms.filter((r) => r.enabled && r.room_enabled)
  if (!enabled.length) return unavailable('idle')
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

export function health(servers: Server[], current: Ref<Server>, mode: Ref<ServiceMode | undefined>) {
  const observed = computed(() => {
    const all = [...servers]
    if (!all.includes(current.value) && current.value.fault && all.length < 12)
      all.push(current.value)
    return all.map((server) => ({ server, ...assess(server) }))
  })
  const history = new WeakMap<Server, { state: State; at: number }[]>()
  watch(
    observed,
    (values) => {
      for (const { server, state } of values) {
        const list = history.get(server) ?? []
        if (list[0]?.state === state) continue
        list.unshift({ state, at: performance.now() })
        history.set(server, list.slice(0, 12))
      }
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
      core: '2.7.2',
      service: service.value,
      servers: observed.value.map(({ server, state, latency_ms }) => ({
        state,
        latency_ms,
        events: (history.get(server) || []).map(({ state, at }) => ({
          state,
          age_s: Math.min(86400, Math.max(0, Math.floor((now - at) / 1000))),
        })),
      })),
    })
  }
  return { observed, service, report }
}
