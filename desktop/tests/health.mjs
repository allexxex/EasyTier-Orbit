// The showcase is a file, and all native commands are mocked in-page.
// No host tasks, installation, downloads from the network, or server requests.
import { chromium } from 'playwright-core'
import assert from 'node:assert/strict'

const entry = new URL('../preview/index.html', import.meta.url)
const browser = await chromium.launch({ channel: 'chrome', headless: true })
const errors = []
try {
  const context = await browser.newContext({
    viewport: { width: 810, height: 568 },
    locale: 'zh-CN',
    offline: true,
    serviceWorkers: 'block',
    reducedMotion: 'reduce',
  })
  await context.route('**/*', (route) => {
    const url = new URL(route.request().url())
    url.hash = ''
    if (url.href === entry.href || ['data:', 'blob:'].includes(url.protocol)) return route.continue()
    errors.push('unexpected traffic')
    return route.abort()
  })
  await context.routeWebSocket(/.*/, (socket) => {
    errors.push('unexpected socket')
    return socket.close()
  })
  const page = await context.newPage()
  page.setDefaultTimeout(6000)
  page.on('pageerror', (e) => errors.push(e.message.slice(0, 100)))
  const id = (name) => page.getByTestId(name)
  const click = (name) => id(name).click()
  const pass = (name) => {
    assert.deepEqual(errors, [])
    console.log('[Orbit] PASS ' + name)
  }
  const layout = async () => {
    assert.ok(
      await page.evaluate(() => {
        const modal = document.querySelector('dialog[open]')
        return (
          modal &&
          modal.scrollWidth <= modal.clientWidth &&
          modal.getBoundingClientRect().bottom < innerHeight
        )
      }),
    )
  }
  await page.goto(entry.href + '#rooms')
  await id('room').first().waitFor()
  await click('settings')
  await layout()
  await click('diagnostics')
  await layout()
  assert.equal(await id('health-row').count(), 3)
  const saved = page.waitForEvent('download')
  await click('diagnostics-export')
  const streamed = await (await saved).createReadStream()
  let payload = ''
  for await (const chunk of streamed) payload += chunk
  assert.doesNotMatch(
    payload,
    /example|周末|朋友|家庭|ORBIT|10\.42|10\.63|hostname|password|address|admin\./,
  )
  assert.deepEqual(
    JSON.parse(payload).servers.map((s) => s.state),
    ['connected', 'connected', 'idle'],
  )
  pass('showcase_redacted_diagnostic_export')
  await page.addInitScript(() => {
    if (location.protocol !== 'file:') return
    window.isTauri = true
    const unavailable = location.hash === '#disabled'
    const servers = ['slow', 'outage', 'expired', 'unknown', 'good'].map((key) => ({
      device: 'https://' + key + '.example.test',
      name: key + '-private',
      admin: '',
      active: true,
    }))
    localStorage.setItem('orbit.servers.v1', JSON.stringify({ servers, remember: true }))
    window.calls = []
    window.result = { configured: !unavailable, version: null, ready: false, bytes: 0 }
    window.__TAURI_INTERNALS__ = {
      transformCallback: () => 1,
      invoke: async (cmd, args) => {
        if (cmd === 'plugin:event|listen') return 1
        if (cmd === 'service_mode')
          return {
            installed: true,
            enabled: true,
            running: false,
            recovering: 1,
            origins: servers.map((s) => s.device),
          }
        if (cmd === 'device') {
          if (args.base.includes('outage')) throw Error('offline')
          if (args.base.includes('expired')) throw Error('unauthorized')
          const latency_ms = args.base.includes('slow')
            ? 140
            : args.base.includes('unknown')
              ? null
              : 27
          return {
            status: 'approved',
            device_id: 'private-id',
            hostname: 'private-host',
            rooms: [
              {
                status: 'running',
                enabled: true,
                room_enabled: true,
                room_id: 'private-room',
                name: 'private-name',
                instance_id: 'private-instance',
                virtual_ip: '10.120.4.8',
                online_members: 3,
                latency_ms,
                members: [{ hostname: 'private-peer' }],
              },
            ],
          }
        }
        if (cmd === 'save_diagnostics') {
          window.report = args.report
          return 'D:\\private\\Downloads\\Orbit-Diagnostics-1.json'
        }
        if (cmd === 'orbit_update') {
          const a = args.action
          window.calls.push(a)
          if (a === 'check' && window.fail) throw Error('update_invalid')
          if (a === 'check') Object.assign(window.result, { version: '0.9.1', bytes: 541000000 })
          if (a === 'download') window.result.ready = true
          return { ...window.result }
        }
        throw Error('unexpected command')
      },
    }
  })
  // Start a fresh document so the native IPC mock is active.
  await page.goto('about:blank')
  await page.goto(entry.href)
  await id('room').first().waitFor()
  await click('settings')
  await page.getByText('有 1 台服务器正在恢复').waitFor()
  await layout()
  await click('diagnostics')
  await layout()
  await click('health-refresh')
  await click('diagnostics-export')
  await page.getByText(/已保存到下载目录/).waitFor()
  assert.doesNotMatch(await id('health-page').getByRole('status').textContent(), /Users|private/)
  const report = await page.evaluate(() => window.report)
  assert.ok(Buffer.byteLength(report) <= 16384)
  assert.doesNotMatch(
    report,
    /private|device_id|token|name|address|password|example|10\.120|unauthorized/,
  )
  const parsed = JSON.parse(report)
  assert.deepEqual(Object.keys(parsed).sort(), ['core', 'servers', 'service', 'version'])
  assert.deepEqual(
    parsed.servers.map((s) => s.state),
    ['relay_slow', 'offline', 'auth', 'relay_unknown', 'connected'],
  )
  for (const s of parsed.servers) {
    assert.deepEqual(Object.keys(s).sort(), ['events', 'latency_ms', 'state'])
    assert.ok(s.events.length && s.events.length <= 12 && s.events[0].state === s.state)
    assert.ok(s.events.every((e) => Number.isInteger(e.age_s) && e.age_s >= 0))
  }
  pass('multiple_servers_auth_relay_offline_no_private_fields')
  await page.getByLabel('返回设置').click()
  await click('updates')
  await layout()
  const calls = () => page.evaluate(() => window.calls)
  assert.deepEqual(await calls(), ['status'])
  assert.equal(await id('update-auto').getAttribute('aria-checked'), 'false')
  await page.evaluate(() => (window.fail = true))
  await click('check-update')
  await page.getByText(/校验未通过/).waitFor()
  assert.deepEqual(await calls(), ['status', 'check', 'status'])
  assert.equal(await id('update-install').count(), 0)
  pass('updates_default_off_and_invalid_metadata')
  await page.evaluate(() => (window.fail = false))
  await click('check-update')
  await click('update-download')
  await click('update-install')
  await click('update-cancel')
  assert.equal((await calls()).includes('install'), false)
  await click('update-install')
  await click('update-confirm')
  await page.getByText('已启动安装程序').waitFor()
  assert.deepEqual((await calls()).slice(-3), ['check', 'download', 'install'])
  pass('manual_update_requires_confirmation')
  await page.reload()
  await id('room').first().waitFor()
  await click('settings')
  await click('updates')
  await click('update-auto')
  await id('update-install').waitFor()
  assert.deepEqual(await calls(), ['status', 'check', 'download'])
  await page.reload()
  await page.waitForFunction(() => window.calls.includes('download'))
  assert.deepEqual(await calls(), ['status', 'check', 'download'])
  pass('opt_in_auto_download_no_auto_install')
  await page.goto('about:blank')
  await page.goto(entry.href + '#disabled')
  await id('room').first().waitFor()
  await click('settings')
  await click('updates')
  assert.ok(await id('update-auto').isDisabled())
  assert.equal(await id('check-update').count(), 0)
  assert.deepEqual(await calls(), ['status'])
  pass('no_update_source_no_network')
} finally {
  await browser.close()
}
