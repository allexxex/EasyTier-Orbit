// Management DTOs of the room service. Keep independent of the browser dashboard.
export type Kind = 'game' | 'isolated' | 'admin'
export type Role = 'owner' | 'member' | 'observer'
export type Cover = 'forest' | 'city' | 'alpine' | 'desert'
export type AdminDevice = {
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
export type AdminRoom = {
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
export type Settings = {
  hub_update?: { panel_available?: boolean; version: string; enabled: boolean; channel: "stable" | "preview"; result: string; available?: string; checked_at?: number; core_version?: string; core_available?: string; core_result?: string }
  relay_update?: { enabled: boolean; channel: "stable" | "preview"; busy: boolean; nodes: { bound: boolean; online: boolean }[] }
  relay_maintenance?: string[]
  relay_maintenance_revision?: string
  relay_status?: RelayObservation[]
  registration_password_required: boolean
  peers: string[]
  relay_transport?: 'dual' | 'tcp'
  subnet_pool: string
  subnet_avoidance?: boolean
  lab: boolean
  config_server: string
  ttl_seconds: number
}
export type RelayObservation = {
  address: string
  state: 'observed' | 'unknown'
  latency_ms: number | null
  connections: number
  rooms: number
  maintenance: boolean
}
export type Relay = { pool_enabled: boolean; available: number; networks: string[] }

export type Mutation = (
  path: string,
  method: 'PATCH' | 'POST' | 'DELETE' | 'PUT',
  body?: unknown,
) => Promise<boolean>
export const errors: Record<string, string> = {
  unauthorized: '管理员账号或密码不正确；请确认本机已被分配独立凭证。',
  admin_device_required: '请先连接设备接入地址并完成报到，或使用服务器所有者入口。',
  admin_password_not_saved: '没有可用的已保存密码，请手动登录。',
  admin_password_change_required: '首次登录必须修改初始密码。',
  invalid_hub_update_request: '无效的更新操作。',
  hub_update_busy: '主控正在执行更新或维护操作，请稍后重试。',
  hub_update_unavailable: '服务器更新控制服务尚未准备就绪。',
  invalid_admin_password: '新密码应为 12–72 字节，且不能与旧密码相同。',
  wrong_current_password: '当前密码不正确。',
  admin_not_assigned: '该设备尚未获得管理员权限。',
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
  subnet_pool_conflict: '剩余网段均与本机网络冲突，请更换默认网段池。',
  subnet_pool_changed: '网段池已更改，请刷新后重试。',
  invalid_subnet_avoidance: '网段避让信息无效，请刷新后重试。',
  network_check_failed: '无法读取本机网络，已取消创建房间。请运行一键自检后重试。',
  revocation_pending: '原凭证正在撤销，请稍后再分配',
  internal_error: '服务暂时不可用，请稍后重试',
}
