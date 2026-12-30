import type { Room } from './api'

export function held(room: Room) {
  return (
    (room.enabled || room.legacy_paused === true) &&
    room.room_enabled &&
    (room.status === 'network_conflict' || room.status === 'network_unverified')
  )
}

export function networkNotice(room: Room) {
  if (!held(room)) return ''
  const retry = room.legacy_paused
    ? '此房间的连接已关闭。问题解决后请手动开启，建议升级主控。'
    : '检查通过后会自动重试。'
  if (room.status === 'network_unverified')
    return '暂时无法核实本机网络。请在「网络诊断」中运行一键自检。' + retry
  const subnet = room.virtual_ip.split('.').slice(0, 3).join('.') + '.0/24'
  const adapter = room.conflict_adapter ? '网卡「' + room.conflict_adapter + '」' : '其他网卡'
  const explanations: Record<string, string> = {
    ip: adapter + '已占用房间地址 ' + room.virtual_ip,
    subnet: '网段 ' + subnet + ' 与' + adapter + '的网段重叠',
    route: '网段 ' + subnet + ' 与' + (room.conflict_adapter ? adapter : '本机') + '的路由冲突',
    other_room: '另一房间正在使用网段 ' + subnet,
    interface: (room.conflict_adapter ? adapter : '房间网卡') + '已有其他 IPv4 地址',
  }
  const cause = explanations[room.conflict_reason ?? ''] ?? '网段 ' + subnet + ' 与本机网络冲突'
  const advice =
    room.conflict_reason === 'other_room'
      ? '请只启用一个重叠的房间，或联系管理员更换网段。'
      : room.conflict_reason === 'interface'
        ? '请在「网络诊断」中运行一键自检。'
        : '请联系管理员更换网段。'
  return cause + '。' + advice + retry
}
