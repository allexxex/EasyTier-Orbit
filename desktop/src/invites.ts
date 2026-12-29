import { invoke } from '@tauri-apps/api/core'
import { demo, origin } from './api'

export function invitation(text: string) {
  // Never normalize a path, credentials or extra parameters into an invitation.
  const parts = /^(https:\/\/[^/?#\\@\s%]+)\/invite#([A-Za-z0-9]{6})$/i.exec(text.trim())
  if (!parts || text.length > 1050 || !text.trim().includes('/invite#')) return null
  try {
    const device = origin(parts[1])
    if (device.length > 1024 || new URL(device).hostname.endsWith('.')) return null
    return { device, code: parts[2].toUpperCase() }
  } catch {
    return null
  }
}

export async function copyInvitation(base: string, code: string) {
  const target = invitation(base.trim().replace(/\/$/, '') + '/invite#' + code)
  if (!target) throw Error('invalid_server')
  if (demo) return navigator.clipboard.writeText(target.device + '/invite#' + target.code)
  await invoke('copy_invite', { base: target.device, code: target.code })
}
