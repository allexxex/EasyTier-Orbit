import { reactive, computed } from 'vue'
import {
  errors,
  label,
  expired,
  type Device,
  type Room,
  type Role,
  type Audit,
  type Settings,
  type Relay,
} from './model'

export const demo = import.meta.env.MODE === 'showcase'
export const desktop = import.meta.env.MODE === 'desktop'
type NativeParent = Window & {
  roomsAdminRequest: (
    path: string,
    method: string,
    body: unknown
  ) => Promise<{ status: number; data: unknown }>
}
const key = 'et.rooms.admin'
const ownerKey = key + '.owner'
let token = demo ? 'preview' : desktop ? '' : sessionStorage.getItem(key) || ''
export type Dialog =
  | 'edit'
  | 'assign'
  | 'device'
  | 'remove'
  | 'block'
  | 'delete'
  | 'rule'
  | 'delivery'
  | 'logout'
  | 'pause'
  | 'grant'
  | 'reset-admin'
  | 'copy'
  | ''
export const ui = reactive({
  auth: !!token,
  owner: demo || desktop || sessionStorage.getItem(ownerKey) !== 'false',
  forcePassword: false,
  initialPassword: '',
  initialDevice: '',
  page: 'rooms',
  modal: '' as Dialog,
  rid: '',
  did: '',
  drawer: '',
  menu: '',
  tab: 'members',
  drag: '',
  drop: '',
  busy: false,
  loading: true,
  error: '',
  syncError: '',
  toast: '',
  alert: false,
  last: '',
  rooms: [] as Room[],
  devices: [] as Device[],
  logs: [] as Audit[],
  settings: null as Settings | null,
  relay: null as Relay | null,
  list: false,
  query: '',
  filter: '全部',
  rule: -1,
  copyText: '',
})
export const deviceMap = computed(() => new Map(ui.devices.map((d) => [d.id, d])))
export const getDevice = (id: string) => deviceMap.value.get(id)
export const nameOf = (id: string) => {
  const d = getDevice(id)
  return d ? label(d) : id
}
export const byRoom = (id: string) => ui.rooms.find((r) => r.id === id)
export const inRoom = (r: Room, id: string) => r.members.find((m) => m.device_id === id)
export const memberships = (id: string) => ui.rooms.filter((r) => inRoom(r, id))
export const assigned = computed(() => new Set(ui.rooms.flatMap((r) => r.members.map((m) => m.device_id))))
export const pool = computed(() => ui.devices.filter((d) => !d.blocked))
export const pending = computed(() => pool.value.filter((d) => !assigned.value.has(d.id)))
export const matches = (d: Device, q: string) =>
  [d.note, d.hostname, d.platform, d.id].join(' ').toLowerCase().includes(q.toLowerCase().trim())
export const room = computed(() => byRoom(ui.rid))
export const device = computed(() => getDevice(ui.did))
export const details = computed(() => byRoom(ui.drawer))
export const reports = computed(() => ui.rooms.flatMap((r) => r.members.map((m) => ({ r, m }))))
let timer: number
export function notice(msg: string, error = false) {
  clearTimeout(timer)
  ui.toast = msg
  ui.alert = error
  timer = window.setTimeout(() => (ui.toast = ''), error ? 4800 : 2800)
}
export function close() {
  ui.modal = ''
  ui.menu = ''
  ui.error = ''
  ui.rid = ''
  ui.did = ''
  ui.copyText = ''
}
export function open(modal: Dialog, rid = '', did = '', index = -1) {
  if (ui.busy) return
  ui.menu = ''
  ui.modal = modal
  ui.rid = rid
  ui.did = did
  ui.rule = index
  ui.error = ''
}
export function show(id: string, tab = 'members') {
  if (ui.busy) return
  close()
  ui.drawer = id
  ui.tab = tab
}
export function navigate(page: string) {
  if (ui.busy) return
  close()
  ui.page = page
  ui.drawer = ''
  window.scrollTo(0, 0)
  if (page === 'logs' || page === 'settings') void refresh()
}
export function menu(id: string) {
  ui.menu = id === ui.menu ? '' : id
}
export async function copy(value: string) {
  ui.menu = ''
  try {
    await navigator.clipboard.writeText(value)
    notice('房间号已复制')
  } catch {
    ui.copyText = value
    open('copy')
  }
}
let rev = 0
function clearLogin() {
  ++rev
  token = ''
  if (!demo && !desktop) { sessionStorage.removeItem(key); sessionStorage.removeItem(ownerKey) }
  close()
  ui.auth = false
  ui.forcePassword = false
  ui.initialPassword = ui.initialDevice = ''
  ui.drawer = ''
  ui.page = 'rooms'
  ui.drag = ''
  ui.drop = ''
  ui.rooms = []
  ui.devices = []
  ui.logs = []
  ui.settings = null
  ui.relay = null
  ui.toast = ''
  ui.last = ''
  ui.syncError = ''
  ui.query = ''
  ui.filter = '全部'
}
export async function call<T>(path: string, method = 'GET', body?: unknown): Promise<T> {
  if (import.meta.env.MODE === 'showcase') return (await import('./sample')).example(path, method, body) as T
  const ticket = token
  let res: Response
  try {
    if (import.meta.env.MODE === 'desktop') {
      const { status, data } = await (window.parent as NativeParent).roomsAdminRequest(
        path,
        method,
        body ?? null
      )
      res = new Response(status === 204 ? null : JSON.stringify(data), { status })
    } else
      res = await fetch('/api/admin/' + path, {
        method,
        cache: 'no-store',
        redirect: 'error',
        signal: AbortSignal.timeout(12000),
        headers: {
          ...(ticket ? { Authorization: 'Bearer ' + ticket } : {}),
          ...(body ? { 'Content-Type': 'application/json' } : {}),
        },
        body: body ? JSON.stringify(body) : undefined,
      })
  } catch {
    throw Error('未能连接管理服务，请检查网络后刷新')
  }
  if (res.status === 204) return undefined as T
  const data = await res.json().catch(() => null)
  if (!res.ok) {
    if (res.status === 401 && ticket && ticket === token) {
      clearLogin()
      throw Error('登录已过期，请重新登录')
    }
    throw Error(errors[data?.error] || '请求失败（' + res.status + '）')
  }
  if (!data) throw Error('管理服务返回了无效响应')
  return data
}
let polling = false
export async function refresh(manual = false) {
  if (!token || ui.forcePassword) return
  const v = ++rev
  polling = true
  try {
    const [rs, ds, settings, logs, relay] = await Promise.all([
      call<Room[]>('rooms'),
      call<Device[]>('devices'),
      call<Settings>('settings'),
      ui.page === 'logs' ? call<Audit[]>('audit') : undefined,
      ui.page === 'settings' ? call<Relay>('relay-networks') : undefined,
    ])
    if (v !== rev) return
    for (const r of rs) {
      r.members ??= []
      r.services ??= []
      r.rules ??= []
    }
    ui.rooms = rs
    ui.devices = ds
    settings.peers ??= []
    ui.settings = settings
    if (logs) ui.logs = logs
    if (relay) ui.relay = relay
    if (ui.drawer && !details.value) ui.drawer = ''
    if ((ui.rid && !room.value) || (ui.did && !device.value)) {
      close()
      notice('目标已移除', true)
    }
    ui.syncError = ''
    ui.last = new Date().toLocaleTimeString('zh-CN', { hour12: false })
    if (manual) notice('已刷新')
  } catch (e) {
    if (!token) ui.error = (e as Error).message
    else if (v === rev) ui.syncError = (e as Error).message
  } finally {
    if (v === rev || !token) {
      ui.loading = false
      polling = false
    }
  }
}
export const poll = () => {
  if (!document.hidden && !ui.busy && !polling && token && !ui.forcePassword) void refresh()
}
export async function login(password: string, deviceId = "") {
  if (ui.busy) return
  ui.busy = true
  ui.error = ''
  try {
    const result = await call<{ token: string; owner?: boolean; must_change_password?: boolean }>('login', 'POST', deviceId ? { password, device_id: deviceId } : { password })
    token = result.token
    ui.owner = result.owner ?? !deviceId
    ui.forcePassword = !!result.must_change_password
    if (ui.forcePassword) {
      ui.auth = false
      if (!demo && !desktop) { sessionStorage.removeItem(key); sessionStorage.removeItem(ownerKey) }
      return
    }
    if (!demo && !desktop) { sessionStorage.setItem(key, result.token); sessionStorage.setItem(ownerKey, String(ui.owner)) }
    ui.auth = true
    ui.loading = true
    await refresh()
  } catch (e) {
    ui.error = (e as Error).message
  } finally {
    ui.busy = false
  }
}
export async function changeAdminPassword(current: string, next: string) {
  if (ui.busy || !token) return
  ui.busy = true
  try {
    await call<void>(ui.owner ? 'password' : 'device-password', 'POST', { current_password: current, new_password: next })
    clearLogin()
    notice('管理员密码已更改，请用新密码登录')
  } finally {
    ui.busy = false
  }
}
export async function logout() {
  if (ui.busy) return
  ui.busy = true
  try {
    await call('logout', 'POST')
    clearLogin()
  } catch (e) {
    if (desktop) clearLogin()
    ui.error = (e as Error).message
  } finally {
    ui.busy = false
  }
}
export async function save(
  path: string,
  method: string,
  body: unknown,
  msg: string,
  after?: (result: unknown) => void
) {
  if (ui.busy) return
  ui.busy = true
  ui.error = ''
  ++rev
  try {
    const data = await call<{initial_admin_password?: string}>(path, method, body)
    if (data?.initial_admin_password && method === 'PATCH' && path.startsWith('devices/')) {
      ui.initialPassword = data.initial_admin_password
      ui.initialDevice = path.slice('devices/'.length)
    }
    await refresh()
    if (token) {
      close()
      if (ui.syncError) notice('已受理，暂时无法获取新状态', true)
      else {
        notice(msg)
        after?.(data)
      }
    }
  } catch (e) {
    if (ui.modal || !token) ui.error = (e as Error).message
    else notice((e as Error).message, true)
    if (token) await refresh()
  } finally {
    ui.busy = false
  }
}
export function reason(r: Room, d: Device) {
  if (d.blocked) return '设备已被拉黑'
  if (inRoom(r, d.id)) return '设备已在此房间内'
  if (r.type === 'admin' && !d.admin) return '仅限管理员设备'
  if (r.deleting || !r.enabled || expired(r)) return '房间当前不可用'
  if (r.members.length >= r.max_members) return '房间已满'
  return ''
}
export function assign(r: Room, d: Device, role: Role = 'member') {
  const fail = reason(r, d)
  if (fail) {
    if (ui.modal) ui.error = fail
    else notice(fail, true)
    return
  }
  void save('rooms/' + r.id + '/members/' + d.id, 'PUT', { role }, label(d) + ' 已分配至 ' + r.name)
}
export function drop(r: Room) {
  const d = getDevice(ui.drag)
  ui.drag = ''
  ui.drop = ''
  if (d) assign(r, d)
}
export function startDrag(e: DragEvent, id: string) {
  ui.drag = id
  ui.menu = ''
  if (e.dataTransfer) {
    e.dataTransfer.effectAllowed = 'copy'
    e.dataTransfer.setData('text/plain', id)
  }
}
