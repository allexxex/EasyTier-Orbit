import { invoke, isTauri } from '@tauri-apps/api/core'
import { listen } from '@tauri-apps/api/event'
export const demo = import.meta.env.MODE === 'showcase' && !isTauri()
export type Member = {
  connection?: 'direct' | 'relay' | 'unknown'
  relay_index?: number
  link_latency_ms?: number
  hostname: string
  role: string
  online: boolean
  virtual_ip: string
  self: boolean
}
export type Room = {
  room_id: string
  instance_id: string
  name: string
  type: string
  cover: string
  virtual_ip: string
  role: string
  status: string
  enabled: boolean
  room_enabled: boolean
  online_members: number
  latency_ms: number | null
  members?: Member[]
  config_version: number
}
export type Snapshot = {
  status: 'blocked' | 'pending' | 'approved'
  device_id: string
  hostname: string
  rooms: Room[]
}
export type Action = 'register' | 'resume' | 'refresh' | 'disconnect' | 'join' | 'toggle'
export type Form = Record<string, string | boolean>
export type Reply = { status: number; data: unknown }
export function origin(input: string) {
  const raw = input.trim()
  if (!/^https?:\/\/[^/?#\\@\s]+\/?$/i.test(raw) || /:\/?$/.test(raw)) throw Error('invalid_server')
  let url: URL
  try {
    url = new URL(raw)
  } catch {
    throw Error('invalid_server')
  }
  if (url.port === '0') throw Error('invalid_server')
  if (url.protocol !== 'https:' && !/^(127\.\d+\.\d+\.\d+|\[::1\])$/.test(url.hostname))
    throw Error('insecure_server')
  return url.origin
}
export async function request(
  base: string,
  action: Action,
  payload: Form = {},
): Promise<Snapshot | null> {
  if (import.meta.env.MODE === 'showcase' && demo)
    return (await import('./sample')).device(base, action, payload)
  return invoke('device', { base, action, payload })
}
export async function manage(base: string, path: string, method: string, body: unknown): Promise<Reply> {
  if (import.meta.env.MODE === 'showcase' && demo)
    return (await import('./sample')).consoleCall(base, path, method, body)
  return invoke('admin', { base, path, method, body })
}
export async function copy(ip: string) {
  if (demo) return navigator.clipboard.writeText(ip)
  return invoke('copy_ip', { ip })
}
export const startup = (enabled: boolean | null) => invoke<boolean>('autostart', { enabled })
export type ServiceMode = {
  installed: boolean
  enabled: boolean
  running: boolean
  recovering?: number
  origins: string[]
}
export const serviceMode = (enabled: boolean | null = null) =>
  invoke<ServiceMode>('service_mode', { enabled })
export type UpdateAction = 'status' | 'check' | 'download' | 'install'
export type UpdateStatus = {
  configured: boolean
  version: string | null
  ready: boolean
  bytes: number
}
export async function update(action: UpdateAction): Promise<UpdateStatus> {
  if (import.meta.env.MODE === 'showcase' && demo) return (await import('./sample')).update(action)
  return invoke('orbit_update', { action })
}
export async function saveDiagnostics(report: string): Promise<string> {
  if (import.meta.env.MODE === 'showcase' && demo) {
    const blob = new Blob([report], { type: 'application/json' })
    const a = document.createElement('a')
    a.href = URL.createObjectURL(blob)
    a.download = 'Orbit-Diagnostics-Demo.json'
    a.click()
    setTimeout(() => URL.revokeObjectURL(a.href), 5000)
    return a.download
  }
  return invoke('save_diagnostics', { report })
}
export const win = (action: string) => invoke('window_action', { action })
export const lock = async () => {
  if (import.meta.env.MODE === 'showcase' && demo) return (await import('./sample')).lockConsole()
  return invoke('lock')
}
export const on = (event: string, callback: () => void) => listen(event, callback)
const messages: Record<string, string> = {
  invalid_server: '请填写完整地址，只包含协议、主机和端口。',
  invalid_name: '服务器名称不能超过 40 个字符。',
  duplicate_server: '此地址已保存，请在服务器列表中选择对应的服务器。',
  server_limit: '最多可添加 12 台服务器，请先移除不再使用的服务器。',
  insecure_server: '远程服务器需要 HTTPS 地址。',
  wrong_device_server: '请使用设备接入地址，或确认服务器已升级。',
  wrong_admin_server: '请填写独立的管理面板地址。',
  invalid_registration_password: '报到密码不正确，请重新输入。',
  unauthorized: '设备凭据已失效。重新报到会创建新身份，需要重新加入房间。',
  forbidden: '无法加入，请检查房间号、密码或加入权限。',
  room_full: '房间人数已满。',
  revocation_pending: '房间权限正在更新，请稍后重试。',
  conflict: '房间状态已发生变化，请刷新。',
  not_found: '找不到这个房间。',
  rate_limited: '请求过于频繁，稍后再试。',
  not_connected: '请先连接服务器。',
  disconnect_first: '请先断开当前连接。',
  credential_store: '无法使用 Windows 凭据管理器。',
  invalid_request: '请检查输入内容。',
  invalid_response: '服务器返回的格式不兼容。',
  offline: '连接失败，请检查网络和地址。',
  server_error: '服务器暂时不可用。',
  core_missing: '未找到 EasyTier 2.7.2，请先检查内核。',
  core_integrity: '内核或运行库校验失败，请检查内核文件。',
  core_check: '暂时无法检查内核，请重试。',
  core_busy: '已有导入任务正在进行。',
  core_download_network: '无法从 GitHub 下载内核。请重试，或选择已解压的本地文件夹。',
  core_download_invalid: '下载来源或文件校验失败，已停止导入。可使用官方原版文件夹重试。',
  core_source: '请选择本地解压后直接包含这三个文件的文件夹，不能使用链接或网络目录。',
  core_write: '无法访问内核目录。请将 Orbit 解压到本地可写的新目录后重试。',
  core_exists: '已有 core 目录，未覆盖任何文件。请重新检查内核。',
  core_installed: '安装版由安装程序管理内核。',
  picker_failed: '无法打开文件夹选择器，请重试或按说明手动导入。',
  core_link: '无法打开浏览器，请使用 README.md 中的官方发布链接。',
  core_start: '内核未能启动，请检查运行目录权限。',
  autostart: '无法修改开机启动设置。',
  service_stopped: '后台服务已停止，请在设置中恢复服务。',
  service_handover_pending:
    '部分服务器尚未由客户端接管，已保留后台服务。请等候重连，或在服务器管理中断开相应连接后重试。',
  service_failed: '服务未能完成切换，请检查 Windows 服务状态后重试。',
  service_store: '无法读取或保存受保护的服务配置。',
  service_conflict: '安装位置或同名服务不匹配，已停止操作。',
  service_unavailable: '请使用 Windows 安装版启用服务模式。',
  diagnostics_save: '无法保存诊断记录，请检查下载目录的权限和可用空间。',
  update_disabled: '此版本未配置更新源，请从原发布渠道获取安装包。',
  update_network: '暂时无法连接更新源，请检查网络后重试。',
  update_invalid: '更新校验未通过，已停止更新。请联系发布者。',
  update_busy: '已有更新任务正在进行，请稍后再试。',
  update_install: '无法启动安装程序，请重新下载或手动安装。',
}
export const reason = (e: unknown) => (e instanceof Error ? e.message : String(e))
export const message = (e: unknown) => messages[reason(e)] || '操作未完成，请稍后重试。'
