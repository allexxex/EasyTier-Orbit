// Showcase only. All data lives in this tab and resets on reload.
import {
  errors,
  expired,
  validRegistrationPassword,
  type Audit,
  type Device,
  type Port,
  type Room,
  type Role,
  type Settings,
} from './model'

const ago = (minutes = 0) => new Date(Date.now() - minutes * 60000).toISOString()
// These fixture IDs give successive devices successive Portrait palettes.
const uuid = (n: number) => String(n).padStart(4, '0') + '0000-0000-4000-8000-000000000004'
const settings: Settings = {
  registration_password_required: false,
  relay_transport: 'dual',
  relay_maintenance: [],
  peers: [
    'tcp://east.example.test:11010',
    'tcp://west.example.test:11010',
    'udp://west.example.test:11010',
  ],
  subnet_pool: '10.84.0.0/16',
  lab: false,
  config_server: 'udp://rooms.example.test:22020',
  ttl_seconds: 3600,
}
const devices: Device[] = [
  ['小林的笔记本', 'LIN-LAPTOP', 'Windows 11'],
  ['Yuki-PC', 'YUKI-PC', 'Windows 11'],
  ['阿森的 iPad', 'ASEN-IPAD', 'iPadOS'],
  ['Orbit-PC', 'Orbit-PC', 'Windows 11'],
  ['橘子汽水', 'Orange-MacBook', 'macOS'],
  ['白夜', 'Yoru-PC', 'Windows 10'],
  ['云朵', 'Cloud-Phone', 'Android'],
  ['七月', 'July-Desktop', 'Windows 11'],
  ['Milo', 'Milo-MacBook', 'macOS'],
  ['小岛 NAS', 'Island-NAS', 'Linux'],
].map(([note, hostname, platform], i) => {
  const online = ![2, 6, 8].includes(i)
  return {
    id: uuid(i),
    note,
    hostname,
    platform,
    online,
    admin: i === 3 || i === 9,
    blocked: false,
    status: 'pending',
    last_seen: ago(online ? 0 : (i + 1) * 13),
    created_at: ago(i < 3 ? (i + 1) * 20 : i * 5400),
  }
})
const logs: Audit[] = []
function record(action: string, target: string, actor = 'admin', at = ago()) {
  logs.unshift({ id: (logs[0]?.id || 0) + 1, at, actor, action, target })
}
function blank(n: number, subnet: string): Room {
  return {
    id: uuid(100 + n),
    name: '',
    type: 'game',
    enabled: true,
    self_join: false,
    room_code: String(100000 + ((n * 73421) % 900000)),
    network_name: 'room-preview-' + n,
    subnet,
    max_members: 254,
    expires_at: null,
    services: [],
    rules: [],
    created_at: ago(),
    members: [],
    issuer: 'ready',
    pending_revocations: 0,
    deleting: false,
  }
}
function add(r: Room, d: Device, role: Role, joined_via = 'drag') {
  const prefix = r.subnet.slice(0, -4)
  let host = 1
  while (r.members.some((m) => m.virtual_ip === prefix + host)) host++
  r.members.push({
    room_id: r.id,
    device_id: d.id,
    role,
    virtual_ip: prefix + host,
    enabled: true,
    joined_via,
    status: 'waiting',
    peers: -1,
    latency_ms: null,
  })
}
const rooms: Room[] = [
  {
    ...blank(1, '10.84.1.0/24'),
    name: '方块生存服',
    cover: 'forest',
    max_members: 10,
    self_join: true,
    services: [{ protocol: 'tcp', port: 25565 }],
  },
  {
    ...blank(2, '10.84.2.0/24'),
    name: '霓虹车队',
    cover: 'city',
    max_members: 8,
    self_join: true,
    services: [{ protocol: 'udp', port: 27015 }],
  },
  { ...blank(3, '10.84.3.0/24'), name: '落日小队', cover: 'desert', type: 'isolated', max_members: 6 },
  {
    ...blank(4, '10.84.4.0/24'),
    name: '私人网络',
    cover: 'alpine',
    type: 'admin',
    max_members: 4,
    enabled: false,
    room_code: undefined,
  },
]
let serial = rooms.length
const relayAddresses = (peers: string[]) => [...new Set(peers.map((v) => new URL(v).host.toLowerCase()))]
const roomRelays = new Map(rooms.map((r) => [r.id, relayAddresses(settings.peers)]))
function settingsView(): Settings {
  const relay_status = relayAddresses(settings.peers).map((address) => {
    const refs = rooms.filter((r) => roomRelays.get(r.id)?.includes(address)).length
    const observed = refs > 0 && address === 'east.example.test:11010'
    return {
      address,
      state: observed ? ('observed' as const) : ('unknown' as const),
      latency_ms: observed ? 18.4 : null,
      connections: observed ? 3 : 0,
      rooms: refs,
      maintenance: !!settings.relay_maintenance?.includes(address),
    }
  })
  const relay_maintenance_revision = JSON.stringify([
    settings.peers,
    settings.relay_transport,
    settings.relay_maintenance,
  ])
  return { ...settings, relay_status, relay_maintenance_revision }
}
rooms.forEach((r, i) => {
  r.created_at = ago((4 - i) * 240)
  record('room.create', r.id, 'admin', r.created_at)
  const order = [
    [3, 4, 5, 6, 7],
    [7, 8, 4, 9],
    [5, 3, 8],
    [9, 3],
  ][i]
  order.forEach((idx, j) => {
    const d = devices[idx],
      role = j ? 'member' : 'owner'
    const via = r.self_join && j ? 'code' : 'drag'
    add(r, d, role, via)
    if (via === 'code') record('member.join', r.id, d.id, ago((4 - i) * 240 - j - 1))
    else record('member.assign.' + role, r.id + '/' + d.id, 'admin', ago((4 - i) * 240 - j - 1))
  })
})
rooms[0].rules.push({
  source_id: devices[4].id,
  target_id: devices[5].id,
  protocol: 'tcp',
  port: 445,
  action: 'deny',
})
record('room.update', rooms[0].id, 'admin', ago(108))
for (const d of devices.slice(0, 3).reverse()) record('device.register', d.id, d.id, d.created_at)

const member = (r: Room, id: string) => r.members.find((m) => m.device_id === id)
function sync() {
  for (const d of devices) {
    d.status = d.blocked ? 'blocked' : rooms.some((r) => member(r, d.id)) ? 'approved' : 'pending'
    if (d.online) d.last_seen = ago()
  }
  for (const r of rooms) {
    const active = r.enabled && !expired(r)
    r.issuer = active ? 'ready' : 'disabled'
    for (const m of r.members) {
      const idx = devices.findIndex((d) => d.id === m.device_id)
      m.status = !active || !m.enabled ? 'disabled' : devices[idx].online ? 'running' : 'offline'
      m.latency_ms = m.status === 'running' ? [18, 32, 12, 8, 23, 16, 21, 29, 38, 11][idx] : null
    }
    const count = r.members.filter((m) => m.status === 'running').length
    for (const m of r.members) m.peers = m.status === 'running' ? count - 1 : -1
  }
}
function fail(code: string): never {
  throw Error(errors[code] || code)
}
function textOK(s: string, n: number) {
  return typeof s === 'string' && !!s.trim() && [...s].length <= n && !/\p{Cc}/u.test(s)
}
function checkPolicy(r: Room) {
  const seen = new Set<string>()
  function checkPort(p: Port, key = '') {
    if (
      !p ||
      !['tcp', 'udp'].includes(p.protocol) ||
      !Number.isInteger(p.port) ||
      p.port < 1 ||
      p.port > 65535
    )
      fail('invalid_policy')
    key += p.protocol + ':' + p.port
    if (seen.has(key)) fail('invalid_policy')
    seen.add(key)
  }
  if (
    !Array.isArray(r.services) ||
    !Array.isArray(r.rules) ||
    r.services.length > 64 ||
    r.rules.length > 256
  )
    fail('invalid_policy')
  for (const p of r.services) checkPort(p)
  for (const rule of r.rules) {
    if (!rule || !['allow', 'deny'].includes(rule.action)) fail('invalid_policy')
    const src = member(r, rule.source_id),
      dst = member(r, rule.target_id)
    if (
      !src ||
      !dst ||
      src === dst ||
      (rule.action === 'allow' && [src.role, dst.role].includes('observer'))
    )
      fail('invalid_rule_members')
    checkPort(rule, rule.source_id + '/' + rule.target_id + '/')
  }
}
function drop(r: Room, id: string) {
  r.members = r.members.filter((m) => m.device_id !== id)
  r.rules = r.rules.filter((p) => p.source_id !== id && p.target_id !== id)
}

const reserved = '10.84.126.0/24'
function pool(s: string) {
  if (typeof s !== 'string' || !/^\d+\.\d+\.\d+\.0\/\d+$/.test(s) || s === reserved)
    fail('invalid_subnet_pool')
  const [a, b, c, , bits] = s.split(/[./]/).map(Number)
  const min = a === 10 ? 8 : a === 172 && b >= 16 && b <= 31 ? 12 : a === 192 && b === 168 ? 16 : 25
  const base = (a * 256 + b) * 256 + c,
    count = 2 ** (24 - bits)
  if (
    s !== [a, b, c, 0].join('.') + '/' + bits ||
    b > 255 ||
    c > 255 ||
    bits < min ||
    bits > 24 ||
    base % count
  )
    fail('invalid_subnet_pool')
  return { base, count }
}
function allocate() {
  const { base, count } = pool(settings.subnet_pool)
  const taken = new Set([reserved, ...rooms.map((r) => r.subnet)])
  for (let i = 1; i <= count; i++) {
    const n = base + (i % count),
      subnet = [n >> 16, (n >> 8) & 255, n & 255, 0].join('.') + '/24'
    if (!taken.has(subnet)) return subnet
  }
  return fail('subnet_pool_exhausted')
}
function relay(raw: string) {
  const parts =
    typeof raw === 'string' && /^(tcp|udp):\/\/(\[[0-9a-f:]+\]|[a-z0-9.-]+):(\d+)\/?$/i.exec(raw.trim())
  if (!parts || !+parts[3] || +parts[3] > 65535) fail('invalid_peers')
  const host = parts[2].toLowerCase()
  if (host.length > 253) fail('invalid_peers')
  if (/^[\d.]+$/.test(host)) {
    const bytes = host.split('.')
    if (bytes.length !== 4 || bytes.some((b) => String(+b) !== b || +b > 255)) fail('invalid_peers')
  } else if (
    !host.startsWith('[') &&
    host.split('.').some((p) => !/^([a-z0-9]|[a-z0-9][a-z0-9-]{0,61}[a-z0-9])$/.test(p))
  )
    fail('invalid_peers')
  try {
    return new URL(parts[1].toLowerCase() + '://' + host + ':' + Number(parts[3])).href
  } catch {
    return fail('invalid_peers')
  }
}
function updateSettings(p: Partial<Settings> & { registration_password?: string }) {
  if (p.relay_maintenance_revision !== undefined) {
    const revision = p.relay_maintenance_revision
    if (p.relay_maintenance === undefined || typeof revision !== 'string' || !revision)
      fail('invalid_relay_maintenance')
    if (revision !== settingsView().relay_maintenance_revision) fail('relay_maintenance_conflict')
  }
  const password = p.registration_password
  if (
    p.peers === undefined &&
    p.subnet_pool === undefined &&
    p.relay_transport === undefined &&
    p.relay_maintenance === undefined &&
    password === undefined
  )
    fail('invalid_json')
  const relay_transport = p.relay_transport === undefined ? settings.relay_transport : p.relay_transport
  if (relay_transport !== 'dual' && relay_transport !== 'tcp') fail('invalid_relay_transport')
  const subnet_pool =
    typeof p.subnet_pool === 'string'
      ? p.subnet_pool.trim()
      : p.subnet_pool === undefined
        ? settings.subnet_pool
        : ''
  pool(subnet_pool)
  const raw = p.peers === undefined ? settings.peers : p.peers
  if (!Array.isArray(raw) || !raw.length || raw.length > 16) fail('invalid_peers')
  const peers = raw.map(relay)
  const addresses = new Set(peers)
  if (addresses.size !== peers.length) fail('invalid_peers')
  if (relay_transport === 'tcp' && peers.some((url) => !addresses.has(url.replace(/^udp:/, 'tcp:'))))
    fail('relay_requires_tcp')
  const endpoints = relayAddresses(peers)
  const requested = p.relay_maintenance
  if (
    requested !== undefined &&
    (!Array.isArray(requested) ||
      new Set(requested).size !== requested.length ||
      requested.some((a) => !endpoints.includes(a)))
  )
    fail('invalid_relay_maintenance')
  const held = endpoints.filter((a) => (requested ?? settings.relay_maintenance)?.includes(a))
  if (held.length === endpoints.length) fail('relay_maintenance_exhausted')
  if (password !== undefined) {
    if (typeof password !== 'string') fail('invalid_json')
    if (password !== '' && !validRegistrationPassword(password))
      fail('registration_password_length_6_to_72_bytes')
    settings.registration_password_required = password !== ''
  }
  record('settings.update', 'global')
  Object.assign(settings, { subnet_pool, peers, relay_transport, relay_maintenance: held })
  return settingsView()
}
function updateDevice(d: Device, p: Partial<Device>) {
  const { admin = d.admin, blocked = d.blocked, note = d.note } = p
  if (typeof admin !== 'boolean' || typeof blocked !== 'boolean') fail('invalid_json')
  if (note !== '' && !textOK(note, 100)) fail('invalid_note')
  if (admin && !blocked && rooms.some((r) => member(r, d.id)?.role === 'observer'))
    fail('admin_cannot_observe')
  d.note = note
  d.blocked = blocked
  d.admin = admin && !blocked
  for (const r of rooms) if (blocked || (r.type === 'admin' && !d.admin)) drop(r, d.id)
  record('device.update', d.id)
  return d
}
type Edit = Partial<Room> & { password?: string; role?: Role }
function edit(p: Edit, old?: Room) {
  const r = old ? structuredClone(old) : blank(serial + 1, allocate())
  if (p.name !== undefined) r.name = typeof p.name === 'string' ? p.name.trim() : ''
  if (!textOK(r.name, 80)) fail('invalid_name')
  if (p.type !== undefined) r.type = p.type
  if (!['game', 'isolated', 'admin'].includes(r.type)) fail('invalid_policy')
  if (old && r.type !== old.type && [r.type, old.type].includes('admin')) fail('不能切换管理房类型')
  if (p.cover !== undefined) {
    if (!['', 'forest', 'city', 'desert', 'alpine'].includes(p.cover)) fail('封面无效')
    r.cover = p.cover
  }
  if (p.enabled !== undefined) r.enabled = p.enabled
  if (typeof r.enabled !== 'boolean') fail('invalid_json')
  if (p.max_members !== undefined) r.max_members = p.max_members
  if (
    !Number.isInteger(r.max_members) ||
    r.max_members < Math.max(1, r.members.length) ||
    r.max_members > 254
  )
    fail('invalid_max_members')
  if (p.expires_at !== undefined) {
    if (
      p.expires_at !== null &&
      (typeof p.expires_at !== 'string' || !(Date.parse(p.expires_at) > Date.now()))
    )
      fail('invalid_expiration')
    r.expires_at = p.expires_at
  }
  if (p.code_only && p.password !== undefined) fail('请选择一种加入方式')
  if (p.code_only) {
    r.code_only = r.self_join = true
  } else if (p.password !== undefined) {
    const n = new TextEncoder().encode(p.password).length
    if (typeof p.password !== 'string' || (p.password !== '' && (!p.password.trim() || n < 6 || n > 72)))
      fail('password_length_6_to_72_bytes')
    r.code_only = false
    r.self_join = !!p.password
  } else if (p.code_only === false && r.code_only) {
    r.code_only = r.self_join = false
  }
  if (r.type === 'admin') {
    if (r.self_join) fail('管理房不支持自助加入')
    delete r.room_code
  }
  if (p.rules !== undefined) r.rules = p.rules
  if (p.services !== undefined) r.services = p.services
  checkPolicy(r)
  if (old) rooms[rooms.indexOf(old)] = r
  else {
    rooms.push(r)
    roomRelays.set(
      r.id,
      relayAddresses(settings.peers).filter((a) => !settings.relay_maintenance?.includes(a))
    )
    serial++
  }
  record(
    !old
      ? 'room.create'
      : p.password !== undefined || p.code_only !== undefined
        ? 'room.password'
        : 'room.update',
    r.id
  )
  return r
}
function changeMember(room: Room, d: Device, method: string, role: Role = 'member') {
  const r = structuredClone(room),
    m = member(r, d.id)
  if (method === 'DELETE') {
    if (!m) fail('not_found')
    drop(r, d.id)
  } else {
    if (!r.enabled || d.blocked || (r.type === 'admin' && !d.admin)) fail('forbidden')
    if (!['owner', 'member', 'observer'].includes(role)) fail('成员身份无效')
    if (role === 'observer' && d.admin) fail('admin_cannot_observe')
    if (m) m.role = role
    else {
      if (r.members.length >= r.max_members) fail('room_full')
      add(r, d, role)
    }
    checkPolicy(r)
  }
  rooms[rooms.indexOf(room)] = r
  record(method === 'DELETE' ? 'member.remove' : 'member.assign.' + role, r.id + '/' + d.id)
  return { accepted: true }
}
function route(path: string, method: string, p: Edit & Partial<Device & Settings>): unknown {
  const [area, id, sub, did] = path.split('/')
  if (method === 'GET') {
    if (path === 'devices') return devices
    if (path === 'rooms') return rooms
    if (path === 'audit') return logs
    if (path === 'settings') return settingsView()
    if (path === 'relay-networks')
      return { pool_enabled: false, available: 0, networks: rooms.map((r) => r.network_name).sort() }
  }
  if (method === 'POST' && path === 'login') return { token: 'preview' }
  if (method === 'POST' && path === 'logout') return
  if (method === 'POST' && path === 'rooms') return edit(p)
  if (method === 'PATCH' && path === 'settings') return updateSettings(p)
  const device = (key: string) => devices.find((d) => d.id === key) ?? fail('not_found')
  if (area === 'devices' && !sub && method === 'PATCH') return updateDevice(device(id), p)
  const r = rooms.find((x) => x.id === id)
  if (area !== 'rooms' || !r) fail('not_found')
  if (!sub && method === 'GET') return r
  if (expired(r)) fail('not_found')
  if (!sub && method === 'PATCH') return edit(p, r)
  if (!sub && method === 'DELETE') {
    rooms.splice(rooms.indexOf(r), 1)
    record('room.delete', id)
    return { accepted: true }
  }
  if (sub === 'members' && did && (method === 'PUT' || method === 'DELETE'))
    return changeMember(r, device(did), method, p.role)
  return fail('not_found')
}
export function example(path: string, method: string, body?: unknown): unknown {
  // Serialize inputs like the real HTTP client, including Vue reactive forms.
  const result = route(path, method, body == null ? {} : JSON.parse(JSON.stringify(body)))
  sync()
  return structuredClone(result)
}
