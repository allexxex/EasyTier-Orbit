import { Gamepad2, ShieldCheck, Boxes, Laptop, Tablet, Smartphone, Monitor, Server } from '@lucide/vue'
import forest from './forest.webp'
import city from './city.webp'
import desert from './desert.webp'
import alpine from './alpine.webp'

export const art = { forest, city, desert, alpine }
export const covers = Object.keys(art) as Cover[]
export const types = { game: '游戏房', isolated: '隔离房', admin: '管理房' }
export const modes = { game: Gamepad2, isolated: Boxes, admin: ShieldCheck }
export const policies = {
  game: '普通玩家可以互访。填写端口后，玩家只能通过这些端口访问房主。',
  isolated: '成员之间默认隔离，可以访问房主。填写端口可限制对房主的访问。',
  admin: '仅限标为管理员的设备。默认允许互访，不提供房间号和密码。',
}
export const roles = { owner: '房主', member: '成员', observer: '观察者' }
export type Kind = keyof typeof types
export type Role = keyof typeof roles
export type Cover = keyof typeof art
export type Device = {
  id: string
  hostname: string
  note: string
  platform: string
  admin: boolean
  admin_credential_state?: string
  blocked: boolean
  last_seen: string | null
  created_at: string
  online: boolean
  status: string
}
export type Member = {
  room_id: string
  device_id: string
  virtual_ip: string
  role: Role
  enabled: boolean
  joined_via: string
  status: string
  latency_ms: number | null
  peers: number
}
export type Port = { protocol: 'tcp' | 'udp'; port: number }
export type Rule = Port & { source_id: string; target_id: string; action: 'allow' | 'deny' }
export type Room = {
  id: string
  name: string
  type: Kind
  cover?: Cover
  room_code?: string
  self_join: boolean
  code_only?: boolean
  network_name: string
  subnet: string
  max_members: number
  expires_at: string | null
  enabled: boolean
  services: Port[]
  rules: Rule[]
  created_at: string
  members: Member[]
  issuer: string
  pending_revocations: number
  deleting: boolean
}
export type Audit = { id: number; at: string; actor: string; action: string; target: string }
export type RelayObservation = {
  address: string
  state: 'observed' | 'unknown'
  latency_ms: number | null
  connections: number
  rooms: number
  maintenance: boolean
}
export type RelayUpdate = {
  enabled: boolean
  channel: 'stable' | 'preview'
  busy: boolean
  nodes: {
    endpoint: string
    bound: boolean
    online: boolean
    enrolling: boolean
    last_seen: number
    version: string
    core_version: string
    result: string
    available?: string
    core_available?: string
    pending?: 'check' | 'apply'
    channel?: 'stable' | 'preview'
    running?: boolean
    expired?: boolean
  }[]
}
export type Settings = {
  hub_update?: { panel_available?: boolean; version: string; enabled: boolean; channel: "stable" | "preview"; result: string; available?: string; checked_at?: number; core_version?: string; core_available?: string; core_result?: string }
  relay_update?: RelayUpdate
  quick_setup?: boolean
  device_url?: string
  registration_password_required: boolean
  relay_transport?: 'dual' | 'tcp'
  relay_maintenance?: string[]
  relay_maintenance_revision?: string
  relay_status?: RelayObservation[]
  peers: string[]
  subnet_pool: string
  lab: boolean
  config_server: string
  ttl_seconds: number
}
export type Relay = { pool_enabled: boolean; available: number; networks: string[] }

// Both invitations and configuration delivery must go to the device listener.
export function deviceOrigin(raw: string): string {
  raw = raw.trim()
  if (!/^https:\/\/[^/?#\\@\s%]+\/?$/i.test(raw) || /:\/?$/.test(raw)) return ''
  try {
    const url = new URL(raw)
    if (url.port === '0' || url.origin.length > 1024 || url.hostname.endsWith('.') ||
        url.origin === location.origin.replace(/\.(?=:\d+$|$)/, '')) return ''
    return url.origin
  } catch { return '' }
}

// Fold exactly adjacent TCP + UDP pairs for the simple editor. Never change the
// order of individual URLs, even when several relays share the same public IP.
export function relayDraft(peers: string[]) {
  const rows = []
  for (let i = 0; i < peers.length; ++i) {
    const url = peers[i]
    if (url.startsWith('tcp://') && peers[i + 1] === 'udp://' + url.slice(6)) {
      rows.push(url.slice(6))
      i++
    } else rows.push(url)
  }
  return rows
}
export function relayURLs(rows: string[]) {
  return rows.flatMap((row) => {
    const address = row.trim()
    return address.includes('://') ? [address] : ['tcp://' + address, 'udp://' + address]
  })
}
export const memberStates: Record<string, string> = {
  running: '运行中',
  waiting: '等待下发',
  issuing: '签发中',
  unknown: '状态未知',
  stopping: '撤销中',
  offline: '离线',
  disabled: '已关闭',
  ip_mismatch: 'IP 异常',
  ip_unassigned: '等待虚拟地址',
  network_pending: '等待设备检查网络',
  network_conflict: '网络冲突',
  network_unverified: '网络待核实',
}
export const roomState = (r: Room) =>
  r.deleting
    ? '删除中'
    : expired(r)
      ? '已过期'
      : !r.enabled
        ? '已暂停'
        : (
            {
              ready: '运行中',
              starting: '启动中',
              disabled: '已停用',
              retrying: '重试中',
              draining: '清理中',
            } as Record<string, string>
          )[r.issuer] || '状态未知'
export const expired = (r: Room) => !!r.expires_at && Date.parse(r.expires_at) <= Date.now()
export const cover = (r: Room) =>
  r.cover || covers[Array.from(r.id).reduce((a, c) => a + c.charCodeAt(0), 0) % 4]
export const active = (r: Room) => r.members.filter((m) => m.status === 'running').length
export const label = (d: Device) => d.note || d.hostname
export const symbol = (d: Device) => {
  const name = d.platform + ' ' + d.hostname + ' ' + d.note
  return /ipad|tablet|平板/i.test(name)
    ? Tablet
    : /phone|android|ios|手机/i.test(name)
      ? Smartphone
      : /book|laptop|笔记本|deck/i.test(name)
        ? Laptop
        : /nas|server|服务器/i.test(name)
          ? Server
          : Monitor
}
export function stamp(v: string | null) {
  return v ? new Date(v).toLocaleString('zh-CN', { hour12: false }) : '—'
}
export function localDate(v: string | null) {
  if (!v) return ''
  const d = new Date(v)
  return new Date(d.getTime() - d.getTimezoneOffset() * 60000).toISOString().slice(0, 16)
}
export function validRegistrationPassword(value: string) {
  const size = new TextEncoder().encode(value).length
  return !!value.trim() && size >= 6 && size <= 72
}
export const errors: Record<string, string> = {
  unauthorized: '管理员密码不正确',
  admin_password_change_required: '首次登录必须修改初始密码。',
  admin_not_assigned: '设备尚未被设为管理员。',
  invalid_hub_update_request: '无效的更新操作。',
  invalid_relay_update_request: '无效的中继更新操作。',
  relay_update_busy: '还有中继任务正在执行或等待领取，请刷新后查看。',
  relay_update_unbound: '请先在目标中继上安装支持统一更新的版本并接入面板。',
  hub_update_busy: '主控正在执行更新或维护操作，请稍后重试。',
  hub_update_unavailable: '服务器更新控制服务尚未准备就绪。',
  invalid_admin_password: '新密码应为 12 到 72 个 UTF-8 字节，不能全为空格或与当前密码相同。',
  wrong_current_password: '当前管理员密码不正确，请重新输入。',
  forbidden: '无权执行此操作，请检查设备权限和房间状态',
  rate_limited: '操作过于频繁，请稍后再试',
  invalid_json: '请检查表单内容及数字格式',
  not_found: '目标已移除，请刷新重试',
  conflict: '当前状态不允许该操作，请检查房间和设备',
  invalid_peers: '请检查中继地址和端口。实验模式只接受回环地址。',
  relay_not_configured: '请先在全局设置中添加中继节点。',
  invalid_relay_endpoint: '中继地址已变化，请重新载入并选择节点。',
  invalid_relay_port: '内部端口应为 1024 到 65535 之间的整数，请避开 21111。',
  invalid_device_url: '请填写独立的 HTTPS 设备接入地址，仅含域名或 IP 和端口。',
  relay_profile_requires_ipv4_tcp: '一键部署最多支持 8 台中继。请用实际 IPv4 地址和 TCP 端口替换示例地址。',
  invalid_tls_pair: '证书与私钥不匹配，或 PEM 格式有误。',
  untrusted_tls_chain: '证书链未通过校验，请检查证书有效期及完整证书链。',
  invalid_tls_host: '请检查证书覆盖的域名或 IP，勿填写协议和端口。',
  tls_update_failed: '证书更新失败，请检查管理服务后重新读取状态。',
  invalid_relay_maintenance: '节点列表已变化，请刷新后重新选择维护节点。',
  relay_maintenance_conflict: '其他管理员已修改中继设置。请刷新后重新选择，当前操作未保存。',
  relay_maintenance_exhausted: '至少保留一台可用于新房间的中继。',
  relay_requires_tcp: '请为每个 UDP 中继添加同主机、同端口的 TCP 地址，或关闭仅用 TCP 连接中继。',
  invalid_relay_transport: '中继连接方式无效，请重新载入设置后再选择。',
  invalid_subnet_pool: '请填写对齐的私有 IPv4 网段（/8 至 /24），避开保留网段 10.84.126.0/24',
  room_full: '房间人数已满',
  invalid_policy: '端口或规则重复、冲突或超出范围',
  invalid_rule_members: '请检查规则涉及的成员。观察者不能参与放行规则。',
  invalid_expiration: '到期时间必须晚于现在',
  invalid_name: '请填写有效的房间名（最多 80 个字符）',
  admin_cannot_observe: '管理设备不能作为观察者',
  invalid_note: '请缩短备注，并去掉控制字符',
  invalid_max_members: '人数上限应为 1 到 254，且不能少于当前人数',
  password_length_6_to_72_bytes: '房间密码长度应为 6 到 72 字节',
  registration_password_length_6_to_72_bytes: '报到密码应为 6 到 72 字节，且不能全为空格',
  relay_pool_exhausted: '中继预留网络名已用完',
  subnet_pool_exhausted: '没有可用网段，请修改默认网段池',
  subnet_pool_conflict: '剩余网段均与创建者的网络冲突，请更换默认网段池。',
  subnet_pool_changed: '网段池已更改，请刷新后重试。',
  invalid_subnet_avoidance: '网段避让信息无效，请刷新后重试。',
  revocation_pending: '原凭证正在撤销，请稍后再分配',
  internal_error: '服务暂时不可用，请稍后重试',
}
