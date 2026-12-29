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
export type Settings = {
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
export const memberStates: Record<string, string> = {
  running: '运行中',
  waiting: '等待下发',
  issuing: '签发中',
  unknown: '状态未知',
  stopping: '撤销中',
  offline: '离线',
  disabled: '已关闭',
  ip_mismatch: 'IP 异常',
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
  forbidden: '无权执行此操作，请检查设备权限和房间状态',
  rate_limited: '操作过于频繁，请稍后再试',
  invalid_json: '请检查表单内容及数字格式',
  not_found: '目标已移除，请刷新重试',
  conflict: '当前状态不允许该操作，请检查房间和设备',
  invalid_peers: '请检查中继地址和端口。实验模式只接受回环地址。',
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
  revocation_pending: '原凭证正在撤销，请稍后再分配',
  internal_error: '服务暂时不可用，请稍后重试',
}
