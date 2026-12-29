// Simulate the native bridge. Never launch Orbit, visit the release URL or touch a real core.
import { chromium } from 'playwright-core'
import assert from 'node:assert/strict'
import { mkdir } from 'node:fs/promises'
import { fileURLToPath } from 'node:url'

const entry = new URL('../preview/index.html', import.meta.url)
const shots = new URL('../screenshots/', import.meta.url)
await mkdir(shots, { recursive: true })
const browser = await chromium.launch({ channel: 'chrome', headless: true })
try {
  const context = await browser.newContext({
    viewport: { width: 810, height: 568 },
    offline: true,
    serviceWorkers: 'block',
    locale: 'zh-CN',
    reducedMotion: 'reduce',
  })
  const errors = []
  await context.route('**/*', (route) => {
    const url = new URL(route.request().url())
    url.hash = ''
    if (url.href === entry.href || url.protocol === 'data:') return route.continue()
    errors.push('network')
    return route.abort()
  })
  await context.routeWebSocket(/.*/, (socket) => {
    errors.push('socket')
    return socket.close()
  })
  const page = await context.newPage()
  page.setDefaultTimeout(6500)
  page.on('pageerror', (e) => errors.push(e.message))
  await page.addInitScript(() => {
    if (location.protocol !== 'file:') return
    localStorage.clear()
    if (location.hash === '#existing') {
      const device = 'https://existing.example.test'
      localStorage.setItem(
        'orbit.servers.v1',
        JSON.stringify({
          remember: true,
          selected: device,
          servers: [{ name: 'test', device, admin: '', active: true }],
        }),
      )
    }
    const installed = location.hash === '#installed'
    window.isTauri = true
    window.coreState = location.hash === '#invalid' ? 'invalid' : 'missing'
    window.picks = [null, 'core_source', 'core_integrity', 'core_write', 'ready']
    window.calls = []
    window.__TAURI_INTERNALS__ = {
      transformCallback: () => 1,
      invoke: async (cmd, args) => {
        if (cmd === 'plugin:event|listen') return 1
        if (cmd === 'service_mode')
          return { installed, enabled: false, running: false, origins: [] }
        if (cmd === 'autostart') return false
        if (cmd === 'orbit_update')
          return { configured: false, ready: false, version: null, bytes: 0 }
        if (cmd === 'core_status') return window.coreState
        if (cmd === 'import_core' || cmd === 'core_release') {
          window.calls.push([cmd, Object.keys(args ?? {})])
          if (cmd === 'core_release') return
          const result = window.picks.shift()
          if (!result) return null
          if (result !== 'ready') throw Error(result)
          window.coreState = result
          return result
        }
        if (cmd === 'device') {
          window.calls.push([cmd, args.action])
          return { status: 'pending', device_id: 'sample', hostname: 'guest', rooms: [] }
        }
        if (cmd === 'lock') return
        window.calls.push(['unexpected', cmd])
        throw Error('unknown command')
      },
    }
  })
  const id = (name) => page.getByTestId(name)
  const click = (name) => id(name).click()
  const calls = () => page.evaluate(() => window.calls)
  const layout = async () => {
    assert.ok(
      await page.evaluate(() => {
        const modal = document.querySelector('dialog[open]')
        return (
          modal &&
          modal.scrollWidth <= modal.clientWidth &&
          modal.scrollHeight <= modal.clientHeight + 1
        )
      }),
    )
  }
  const load = async (hash = '') => {
    await page.goto('about:blank')
    await page.goto(entry.href + hash)
    await id('core-setup').waitFor()
    assert.equal(await id('join-open').count(), 0)
  }
  await load()
  const address = 'https://play.example.test'
  await id('address').fill(address)
  await id('address').press('Enter')
  await id('core-pick').waitFor()
  await layout()
  await page.screenshot({ path: fileURLToPath(new URL('core-import.png', shots)) })
  assert.deepEqual(await calls(), [])
  await click('core-release')
  await click('core-pick')
  assert.equal(await page.getByRole('alert').count(), 0)
  for (const text of ['请选择本地', '所选文件与官方', '无法访问内核目录']) {
    await click('core-pick')
    await page.getByRole('alert').filter({ hasText: text }).waitFor()
    await layout()
  }
  await click('core-pick')
  await id('core-state').filter({ hasText: '已就绪' }).waitFor()
  assert.equal(await id('core-pick').count(), 0)
  await click('core-done')
  assert.equal(await id('address').inputValue(), address)
  assert.deepEqual(await calls(), [['core_release', []], ...Array(5).fill(['import_core', []])])
  await click('connect')
  await id('join-open').waitFor()
  assert.deepEqual((await calls()).at(-1), ['device', 'register'])
  assert.doesNotMatch(
    await page.evaluate(() => JSON.stringify(localStorage)),
    /exe|dll|[a-z]:\\|coreState/i,
  )
  console.log('[Orbit] PASS import_cancel_reject_retry_then_explicit_registration')
  await load('#invalid')
  await click('core-setup')
  await page.getByText(/不会覆盖/).waitFor()
  assert.equal(await id('core-pick').count(), 0)
  await page.evaluate(() => {
    window.coreState = 'ready'
  })
  await click('core-refresh')
  await id('core-state').filter({ hasText: '已就绪' }).waitFor()
  await click('core-done')
  await id('connect').waitFor()
  assert.deepEqual(await calls(), [])
  await load('#installed')
  await click('settings')
  await click('core-settings')
  await page.getByText(/修复安装/).waitFor()
  assert.equal(await id('core-pick').count(), 0)
  await click('core-done')
  await id('settings-page').waitFor()
  assert.deepEqual(await calls(), [])
  console.log('[Orbit] PASS no_overwrite_manual_recheck_and_installed_read_only')
  await load('#existing')
  await id('address').waitFor()
  assert.equal(await id('address').inputValue(), 'https://existing.example.test')
  assert.deepEqual(await calls(), [])
  assert.equal(
    await page.evaluate(
      () => JSON.parse(localStorage.getItem('orbit.servers.v1')).servers[0].active,
    ),
    true,
  )
  console.log('[Orbit] PASS missing_core_preserves_reconnect_profile_without_contacting_server')
  await load()
  await click('first-add')
  await id('admin-address').fill('https://admin.example.test')
  await click('server-save')
  await id('admin-password').waitFor()
  assert.deepEqual(await calls(), [])
  assert.deepEqual(errors, [])
  console.log('[Orbit] PASS admin_only_without_core_and_no_background_requests')
} finally {
  await browser.close()
}
