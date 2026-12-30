import { computed, reactive, ref } from 'vue'
import { demo, origin, type Snapshot } from './api'
import type { Fault } from './health'
import { held } from './roomNetwork'

const key = 'orbit.servers.v1'
export const limit = 12
export interface Profile {
  name: string
  device: string
  admin: string
}
export function server(input: Profile = { name: '', device: '', admin: '' }) {
  return reactive({
    ...input,
    address: input.device,
    active: false,
    resumePending: false,
    invitation: '',
    stale: false,
    data: null as Snapshot | null,
    syncing: false,
    pending: '',
    ticket: 0,
    wantPass: false,
    replaceInvalid: false,
    error: '',
    fault: null as Fault | null,
  })
}
export type Server = ReturnType<typeof server>
export const title = (s: Profile) =>
  s.name || (s.device || s.admin ? new URL(s.device || s.admin).host : '新服务器')
export const connected = (s: Server) => s.active && !s.stale && !!s.data && s.data.status !== 'blocked'
export const pausedRooms = (s: Server) =>
  connected(s) ? s.data?.rooms.filter(held).length ?? 0 : 0
export function status(s: Server) {
  if (s.resumePending) return '等待恢复'
  if (s.stale) return '正在重连'
  if (s.data?.status === 'blocked') return '受限'
  if (connected(s)) {
    const paused = pausedRooms(s)
    if (paused) return paused + ' 个房间暂停连接'
    return s.data?.rooms.length ? s.data.rooms.length + ' 个房间' : '等待分配'
  }
  if (s.pending) return '连接中'
  if (s.wantPass) return '需要密码'
  return s.device ? '未连接' : '仅管理'
}
export function reset(s: Server) {
  s.ticket++
  s.active = s.syncing = s.stale = s.replaceInvalid = s.wantPass = false
  s.resumePending = false
  s.invitation = ''
  s.pending = s.error = ''
  s.fault = null
  s.data = null
}
function read(k: string) {
  try {
    return demo ? '' : localStorage.getItem(k) || ''
  } catch {
    return ''
  }
}
export function profiles(notify: (text: string) => void) {
  const servers = reactive<Server[]>([])
  const current = ref(server())
  const remember = ref(read('orbit.reconnect') !== 'off')
  const online = computed(() => servers.filter(connected).length)
  function validate(p: Profile, editing?: Server): Profile {
    const name = p.name.trim()
    const device = p.device.trim() ? origin(p.device) : ''
    const admin = p.admin.trim() ? origin(p.admin) : ''
    if (!device && !admin) throw Error('invalid_server')
    if (name.length > 40 || /[\u0000-\u001f]/.test(name)) throw Error('invalid_name')
    if (device && device === admin) throw Error('wrong_admin_server')
    if (
      servers.some(
        (s) => s !== editing && ((device && s.device === device) || (admin && s.admin === admin)),
      )
    )
      throw Error('duplicate_server')
    if (servers.some((s) => (device && device === s.admin) || (admin && admin === s.device)))
      throw Error('wrong_admin_server')
    if (servers.length >= limit && (!editing || !servers.includes(editing))) throw Error('server_limit')
    return { name, device, admin }
  }
  const saved = read(key)
  if (saved) {
    try {
      const state = JSON.parse(saved)
      remember.value = state.remember !== false
      for (const item of state.servers.slice(0, limit)) {
        try {
          const s = server(validate(item))
          s.active = !!s.device && remember.value && item.active === true
          servers.push(s)
          if ((s.device || s.admin) === state.selected) current.value = s
        } catch {
          /* Skip invalid entries without losing the remaining profiles. */
        }
      }
    } catch {
      notify('无法读取服务器列表')
    }
  } else if (read('orbit.device')) {
    try {
      const s = server({ name: '', device: origin(read('orbit.device')), admin: '' })
      s.active = remember.value && read('orbit.active') === '1'
      servers.push(s)
    } catch {
      /* Ignore invalid legacy preferences. */
    }
  }
  if (!servers.includes(current.value) && servers.length) current.value = servers[0]
  function save() {
    if (demo) return
    try {
      // Never persist a session, password, room snapshot, or pending user input.
      localStorage.setItem(
        key,
        JSON.stringify({
          selected: current.value.device || current.value.admin,
          remember: remember.value,
          servers: servers.map(({ name, device, admin, active, resumePending }) => ({
            name, device, admin, active: active || resumePending,
          })),
        }),
      )
      for (const old of ['orbit.device', 'orbit.active', 'orbit.reconnect']) localStorage.removeItem(old)
    } catch {
      notify('无法保存服务器列表，重启后更改会丢失')
    }
  }
  return { servers, current, online, remember, validate, save }
}
