import { Building2, MountainSnow, Sunset, Trees } from '@lucide/vue'
import type { AdminRoom, AdminDevice, Kind, Cover } from './types'

export const covers = {
  forest: { name: '森林', icon: Trees },
  city: { name: '城市', icon: Building2 },
  alpine: { name: '雪山', icon: MountainSnow },
  desert: { name: '日落', icon: Sunset },
}
export const kinds: Record<Kind, string> = { game: '游戏房', isolated: '隔离房', admin: '管理房' }
export const roles = { member: '成员', owner: '房主', observer: '观察者' }
export const cover = (r: AdminRoom): Cover =>
  r.cover && Object.hasOwn(covers, r.cover) ? r.cover : 'forest'
export const deviceName = (d: AdminDevice) => d.note || d.hostname
export const expired = (r: AdminRoom) => !!r.expires_at && Date.parse(r.expires_at) <= Date.now()
export const available = (r: AdminRoom) => r.enabled && !r.deleting && !expired(r)
const issuers: Record<string, string> = {
  ready: '运行中',
  starting: '启动中',
  retrying: '重试中',
  draining: '清理中',
  disabled: '已停用',
}
export const state = (r: AdminRoom) =>
  r.deleting ? '删除中' : expired(r) ? '已过期' : !r.enabled ? '已暂停' : issuers[r.issuer] || '待同步'
export const memberStates: Record<string, string> = {
  running: '运行中',
  waiting: '待下发',
  issuing: '签发中',
  stopping: '撤销中',
  offline: '离线',
  disabled: '已关闭',
  ip_mismatch: 'IP 异常',
  ip_unassigned: '等待虚拟地址',
  network_pending: '等待设备检查网络',
  network_conflict: '网络冲突',
  network_unverified: '网络待核实',
  unknown: '状态未知',
}
export const running = (r: AdminRoom) => r.members.filter((m) => m.status === 'running').length
