// In-memory fixtures. This module is only imported in the showcase build.
import type { Action, CertificateAction, Form, Reply, Room, Snapshot, UpdateAction, UpdateStatus } from './api'
import type { AdminDevice, AdminRoom, Audit, Member, Role, Settings } from './admin/types'
const now = () => new Date().toISOString()
const ago = (n: number) => new Date(Date.now() - n * 60000).toISOString()
const demoPass = 'orbit-demo'
const trusted = new Map<string, string>()
export function serverCertificate(base: string, action: CertificateAction, fingerprint: string) {
  const shown = location.hash === '#replaced'
    ? '15d408ee2111930572d4b985d699ada27ec67d885004eaab10bb12ac3459823a'
    : 'e5f36482ad39fa81d0b63eaf9b862f7816a0829c024bb31e6adc12c253b90cd4'
  const saved = trusted.get(base)
  if (action === 'forget') {
    if (!saved || fingerprint !== saved) throw Error('certificate_changed')
    trusted.delete(base)
    fixtures.delete(base)
    if (unlocked === base) lockConsole()
  } else if (action !== 'status') {
    if (saved && saved !== shown) throw Error('certificate_changed')
    if (action === 'trust') {
      if (fingerprint !== shown) throw Error('certificate_changed')
      trusted.set(base, shown)
    }
  }
  return { base, trusted: trusted.has(base), fingerprint: action === 'probe' ? shown : trusted.get(base) || '' }
}
const relayAddresses = (peers: string[]) => [
  ...new Set(peers.map((v) => new URL(v).host.toLowerCase())),
]
const simulated: UpdateStatus = { configured: true, github: true, version: null, ready: false, bytes: 0 }
export async function update(action: UpdateAction) {
  await new Promise((resolve) => setTimeout(resolve, 100))
  if (action === 'check') Object.assign(simulated, { version: '0.8.1', bytes: 47200000 })
  if (action === 'download' && simulated.version) simulated.ready = true
  if (action === 'install' && !simulated.ready) throw Error('update_install')
  return { ...simulated }
}
function fixture(base: string) {
  const team = base === 'https://team.example.test'
  const pool = team ? '10.63.' : '10.42.'
  const names = team
    ? ['搭建小队', '周五晚场', '山谷营地', '沙丘探险']
    : ['周末生存服', '深夜小队', '山谷营地', '沙丘探险']
  const devices: AdminDevice[] = ['My Desktop', '极光', '阿树', 'Mika', '小白', 'Rin'].map(
    (note, i) => ({
      id: 'd' + i,
      hostname: ['ORBIT-PC', 'Aurora-PC', 'Tree', 'Mika-PC', 'White', 'Rin'][i],
      note,
      platform: i === 4 ? 'iPadOS' : 'Windows',
      admin: i === 1,
      online: i < 4,
      blocked: false,
      status: 'pending',
      created_at: ago(1000 + i * 25),
      last_seen: ago(i < 4 ? 0 : i * 3),
    }),
  )
  const settings: Settings = {
    peers: ['tcp://relay-a.example.test:11010', 'tcp://relay-b.example.test:11010'],
    relay_transport: 'dual',
    relay_maintenance: [],
    subnet_pool: pool + '0.0/16',
    lab: false,
    config_server: 'tcp://config.example.test:22020',
    ttl_seconds: 3600,
    registration_password_required: base.includes('protected.'),
  }
  let serial = 0
  const roomRelays = new Map<string, string[]>()
  function settingsView(): Settings {
    const relay_status = relayAddresses(settings.peers).map((address) => {
      const refs = rooms.filter((r) => roomRelays.get(r.id)?.includes(address)).length
      const observed = refs > 0 && address === 'relay-a.example.test:11010'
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
  function create(name: string): AdminRoom {
    const i = serial++
    roomRelays.set(
      's' + i,
      relayAddresses(settings.peers).filter((a) => !settings.relay_maintenance?.includes(a)),
    )
    return {
      id: 's' + i,
      name,
      type: 'game',
      cover: (['forest', 'city', 'alpine', 'desert'] as const)[i % 4],
      room_code: 'ORBIT' + (i + 1),
      self_join: true,
      network_name: 'example-' + i,
      subnet: pool + (i + 1) + '.0/24',
      max_members: 12,
      expires_at: null,
      enabled: true,
      services: [],
      rules: [],
      created_at: ago(1200 + i * 120),
      members: [],
      issuer: 'ready',
      pending_revocations: 0,
      deleting: false,
    }
  }
  function add(r: AdminRoom, id: string, role: Role) {
    const existing = r.members.find((m) => m.device_id === id)
    if (existing) {
      existing.role = role
      return
    }
    const addr = id === 'd0' ? [8, 5, 9, 7][Number(r.id.slice(1))] || 6 : Number(id.slice(1)) + 10
    const m: Member = {
      room_id: r.id,
      device_id: id,
      virtual_ip: r.subnet.slice(0, -4) + addr,
      role,
      enabled: true,
      joined_via: 'admin',
      status: 'running',
      latency_ms: null,
      peers: 0,
    }
    r.members.push(m)
  }
  const rooms = names.map(create)
  const passwords = new Map(rooms.map((r) => [r.id, demoPass]))
  rooms[3].code_only = true
  passwords.delete(rooms[3].id)
  const audit: Audit[] = rooms.map((r, i) => ({
    id: 4 - i,
    at: r.created_at,
    action: 'room.create',
    target: r.id,
    actor: 'admin',
  }))
  rooms.forEach((r, i) => {
    for (let j = 1; j < [4, 2, 1, 3][i]; j++) add(r, 'd' + j, j === 1 ? 'owner' : 'member')
    if (i < (team ? 1 : base === 'https://play.example.test' ? 3 : 0)) {
      add(r, 'd0', 'member')
      if (i === 2) r.members[r.members.length - 1].enabled = false
    }
  })
  function update() {
    for (const d of devices)
      d.status = d.blocked
        ? 'blocked'
        : rooms.some((r) => r.members.some((m) => m.device_id === d.id))
          ? 'approved'
          : 'pending'
    for (const r of rooms) {
      r.issuer = r.enabled ? 'ready' : 'disabled'
      for (const m of r.members) {
        const d = devices.find((d) => d.id === m.device_id)!
        m.status =
          !r.enabled || !m.enabled ? 'disabled' : d.online && !d.blocked ? 'running' : 'offline'
        m.latency_ms = m.status === 'running' ? [18, 32, 26, 24][Number(r.id.slice(1)) % 4] : null
      }
    }
  }
  function mine(): Room[] {
    update()
    return rooms.flatMap((r) => {
      const self = r.members.find((m) => m.device_id === 'd0')
      if (!self) return []
      const members = r.members.map((m, i) => ({
        hostname: '玩家 ' + String(i + 1).padStart(2, '0'),
        role: m.role,
        online: m.status === 'running',
        virtual_ip: m.virtual_ip,
        self: m === self,
      }))
      return [
        {
          ...self,
          name: r.name,
          type: r.type,
          instance_id: 'i' + r.id,
          room_enabled: r.enabled,
          online_members: members.filter((m) => m.online).length,
          cover: r.cover || 'forest',
          config_version: 1,
          members: r.type === 'game' && self.enabled ? members : undefined,
        },
      ]
    })
  }
  return {
    devices,
    rooms,
    settings,
    settingsView,
    passwords,
    audit,
    create,
    add,
    mine,
    update,
    registered: false,
    connected: false,
    registration: settings.registration_password_required ? demoPass : '',
  }
}
const fixtures = new Map<string, ReturnType<typeof fixture>>()
function get(key: string) {
  if (!fixtures.has(key)) fixtures.set(key, fixture(key))
  return fixtures.get(key)!
}
export async function device(
  base: string,
  action: Action,
  payload: Form,
): Promise<Snapshot | null> {
  await new Promise((resolve) => setTimeout(resolve, 95))
  if (base.includes('admin.')) throw Error('wrong_device_server')
  const f = get(base)
  if (action === 'disconnect') {
    f.connected = false
    return null
  }
  if (action === 'register' && !f.registered) {
    if (f.registration) {
      if (!payload.registration_password) throw Error('registration_password_required')
      if (payload.registration_password !== f.registration)
        throw Error('invalid_registration_password')
    }
    f.registered = true
  }
  if (!f.registered) return null
  if (action === 'register' || action === 'resume') f.connected = true
  if (!f.connected) throw Error('not_connected')
  if (action === 'join') {
    const r = f.rooms.find((r) => r.room_code === payload.room_code)
    if (
      !r ||
      !r.self_join ||
      !r.enabled ||
      r.type === 'admin' ||
      f.devices[0].blocked ||
      (r.code_only
        ? !!payload.password
        : !payload.password || f.passwords.get(r.id) !== payload.password)
    )
      throw Error('forbidden')
    f.add(r, 'd0', 'member')
  }
  if (action === 'toggle') {
    const m = f.rooms
      .find((r) => r.id === payload.room_id)
      ?.members.find((m) => m.device_id === 'd0')
    if (!m) throw Error('not_found')
    m.enabled = !!payload.enabled
  }
  const blocked = f.devices[0].blocked
  const rooms = blocked ? [] : f.mine()
  return {
    status: blocked ? 'blocked' : rooms.length ? 'approved' : 'pending',
    device_id: 'd0',
    hostname: 'My Desktop',
    rooms,
  }
}
let unlocked = ''
const pairs = new Map<string, string>()
export function pair(base: string, device: string) {
  pairs.set(base, device || base)
}
export function lockConsole() {
  unlocked = ''
}
const ok = (data: unknown = {}): Reply => ({ status: 200, data: JSON.parse(JSON.stringify(data)) })
const fail = (error = 'not_found', status = 400): Reply => ({ status, data: { error } })
export function consoleCall(base: string, path: string, method: string, input: unknown): Reply {
  const body = JSON.parse(JSON.stringify(input || {}))
  if (path === 'login') {
    unlocked = ''
    if (body.password !== demoPass) return fail('unauthorized', 401)
    unlocked = base
    return ok()
  }
  if (!unlocked || base !== unlocked) return fail('unauthorized', 401)
  if (path === 'logout') {
    lockConsole()
    return ok()
  }
  const f = get(pairs.get(base) ?? base)
  f.update()
  const [type, id, sub, did] = path.split('/')
  const room = f.rooms.find((r) => r.id === id)
  if (method === 'GET') {
    if (type === 'devices') return ok(f.devices)
    if (type === 'rooms') return ok(f.rooms)
    if (type === 'settings') return ok(f.settingsView())
    if (type === 'relay-networks') return ok({ pool_enabled: false, networks: [], available: 0 })
    if (type === 'audit') return ok(f.audit)
    return fail()
  }
  let action = '',
    target = id
  if (type === 'settings') {
    action = 'settings.update'
    target = 'global'
    if ('relay_maintenance_revision' in body) {
      const revision = body.relay_maintenance_revision
      if (body.relay_maintenance === undefined || typeof revision !== 'string' || !revision)
        return fail('invalid_relay_maintenance')
      if (revision !== f.settingsView().relay_maintenance_revision)
        return fail('relay_maintenance_conflict', 409)
    }
    if ('relay_transport' in body) {
      if (body.relay_transport !== 'dual' && body.relay_transport !== 'tcp')
        return fail('invalid_relay_transport')
    }
    const transport = body.relay_transport ?? f.settings.relay_transport
    const peers: string[] = body.peers ?? f.settings.peers
    let endpoints: string[]
    try {
      if (
        !Array.isArray(peers) ||
        !peers.length ||
        peers.length > 16 ||
        peers.some((p) => !/^(tcp|udp):\/\//i.test(p) || !new URL(p).port)
      )
        return fail('invalid_peers')
      endpoints = relayAddresses(peers)
    } catch {
      return fail('invalid_peers')
    }
    const requested = body.relay_maintenance
    if (
      requested !== undefined &&
      (!Array.isArray(requested) ||
        new Set(requested).size !== requested.length ||
        requested.some((a: string) => !endpoints.includes(a)))
    )
      return fail('invalid_relay_maintenance')
    const held = endpoints.filter((a) => (requested ?? f.settings.relay_maintenance)?.includes(a))
    if (held.length === endpoints.length) return fail('relay_maintenance_exhausted')
    if (transport === 'tcp') {
      const addresses = new Set(peers.map((peer) => peer.trim().toLowerCase()))
      for (const address of addresses) {
        if (!addresses.has(address.replace(/^udp:\/\//, 'tcp://')))
          return fail('relay_requires_tcp')
      }
    }
    f.settings.relay_transport = transport
    f.settings.relay_maintenance = held
    if (body.peers) f.settings.peers = body.peers
    if (body.subnet_pool) f.settings.subnet_pool = body.subnet_pool
    if ('registration_password' in body) {
      f.settings.registration_password_required = !!body.registration_password
      f.registration = body.registration_password
    }
  } else if (type === 'devices') {
    const d = f.devices.find((d) => d.id === id)
    if (!d) return fail()
    Object.assign(d, body)
    action = 'device.update'
  } else if (type === 'rooms' && sub === 'members' && room) {
    if (method === 'DELETE') {
      room.members = room.members.filter((m) => m.device_id !== did)
      room.rules = room.rules.filter((r) => r.source_id !== did && r.target_id !== did)
      action = 'member.remove'
    } else {
      f.add(room, did, body.role)
      action = 'member.assign.' + body.role
    }
    target += '/' + did
  } else if (type === 'rooms' && method === 'DELETE' && room) {
    f.rooms.splice(f.rooms.indexOf(room), 1)
    action = 'room.delete'
  } else if (type === 'rooms' && (room || method === 'POST')) {
    const r = room || f.create(body.name)
    const { password, code_only, ...fields } = body
    if (code_only && password !== undefined) return fail('invalid_join_mode')
    if ((fields.type || r.type) === 'admin' && (code_only || password))
      return fail('admin_self_join_forbidden')
    if (password && (!password.trim() || !validLength(password)))
      return fail('password_length_6_to_72_bytes')
    if (!room) f.rooms.unshift(r)
    target = r.id
    action = room ? 'room.update' : 'room.create'
    Object.assign(r, fields)
    if (
      password !== undefined ||
      code_only ||
      (code_only === false && r.code_only) ||
      !room ||
      r.type === 'admin'
    ) {
      r.code_only = code_only === true && r.type !== 'admin'
      r.self_join = r.code_only || (!!password && r.type !== 'admin')
      if (r.type === 'admin') delete r.room_code
      if (r.self_join && !r.code_only) f.passwords.set(r.id, password)
      else f.passwords.delete(r.id)
    }
  } else return fail()
  f.audit.unshift({ id: f.audit.length + 1, action, target, at: now(), actor: 'admin' })
  return ok()
}
function validLength(password: string) {
  const bytes = new TextEncoder().encode(password).length
  return bytes >= 6 && bytes <= 72
}
