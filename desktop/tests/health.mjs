// The showcase is a file, and all native commands are mocked in-page.
// No host tasks, installation, downloads from the network, or server requests.
import { chromium } from 'playwright-core'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { fileURLToPath } from 'node:url'
import { mkdir } from 'node:fs/promises'
import './health-history.mjs'

const { version } = JSON.parse(readFileSync(new URL('../package.json', import.meta.url), 'utf8'))
const [major, minor, patch] = version.split('.').map(Number)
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
    if (url.href === entry.href || ['data:', 'blob:'].includes(url.protocol))
      return route.continue()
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
  await page.addInitScript(
    (nextVersion) => {
      if (location.protocol !== 'file:') return
      window.isTauri = true
      const unavailable = location.hash === '#disabled'
      const github = ['#public', '#auto-idle'].includes(location.hash)
      const automaticIdle = location.hash === '#auto-idle'
      if (location.hash === '#public') {
        for (const p of ['auto', 'check', 'install', 'channel']) localStorage.removeItem('orbit.update.' + p)
      }
      const servers = ['slow', 'outage', 'expired', 'unknown', 'good'].map((key) => ({
        device: 'https://' + key + '.example.test',
        name: key + '-private',
        admin: '',
        active: !automaticIdle,
      }))
      localStorage.setItem('orbit.servers.v1', JSON.stringify({ servers, remember: true }))
      window.calls = []
      window.result = { configured: !unavailable, github, version: null, ready: false, bytes: 0 }
      window.__TAURI_INTERNALS__ = {
        transformCallback: () => 1,
        invoke: async (cmd, args) => {
          if (cmd === 'plugin:event|listen') return 1
          if (cmd === 'core_status') return 'ready'
          if (cmd === 'service_mode')
            return {
              installed: !github,
              enabled: !github,
              running: false,
              recovering: 1,
              origins: servers.map((s) => s.device),
            }
          if (cmd === 'device') {
            if (args.base.includes('outage')) throw Error('offline')
            if (args.base.includes('expired')) throw Error('unauthorized')
            if (args.base.includes('slow') && window.slow === 'offline') throw Error('offline')
            const latency_ms = args.base.includes('slow')
              ? (window.slow ?? 140)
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
            window.updateChannel = args.channel
            window.calls.push(a)
            if (a === 'check' && window.fail) throw Error('update_invalid')
            if (a === 'check')
              Object.assign(window.result, { version: nextVersion, bytes: 541000000 })
            if (a === 'download') window.result.ready = true
            return { ...window.result }
          }
          throw Error('unexpected command')
        },
      }
    },
    [major, minor, patch + 1].join('.'),
  )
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
  assert.equal(parsed.version, version)
  assert.deepEqual(Object.keys(parsed).sort(), ['core', 'servers', 'service', 'version'])
  assert.deepEqual(
    parsed.servers.map((s) => s.state),
    ['relay_slow', 'offline', 'auth', 'relay_unknown', 'connected'],
  )
  for (const s of parsed.servers) {
    assert.deepEqual(Object.keys(s).sort(), ['events', 'latency_ms', 'state'])
    assert.ok(s.events.length && s.events.length <= 12 && s.events[0].state === s.state)
    assert.ok(s.events.every((e) => Number.isInteger(e.age_s) && e.age_s >= 0))
    assert.ok(s.events.every((e) => Object.keys(e).sort().join(',') === 'age_s,state'))
  }
  pass('multiple_servers_auth_relay_offline_no_private_fields')
  const toggles = id('health-toggle')
  const slow = toggles.first()
  await slow.click()
  assert.equal(await slow.getAttribute('aria-expanded'), 'true')
  assert.equal(await id('health-latest').textContent(), '140 ms')
  await page.evaluate(() => {
    window.slow = 'offline'
  })
  await click('health-refresh')
  await id('health-latest').filter({ hasText: '—' }).waitFor()
  assert.equal(await id('health-peak').textContent(), '140 ms')
  await page.evaluate(() => {
    window.slow = 0
  })
  await click('health-refresh')
  await id('health-latest').filter({ hasText: '< 1 ms' }).waitFor()
  assert.equal(await id('health-peak').textContent(), '140 ms')
  assert.ok(parseInt(await id('health-count').textContent(), 10) >= 2)
  assert.match(await id('health-trace').getAttribute('d'), /M.*M/)
  assert.match(await id('health-events').textContent(), /连接正常.*接入服务不可达.*链路延迟偏高/)
  // Fill the mock chart with a changing signal and a second, visible gap.
  for (const ms of [
    31,
    39,
    42,
    35,
    28,
    34,
    55,
    65,
    53,
    69,
    113,
    'offline',
    51,
    42,
    34,
    39,
    36,
    29,
    31,
    28,
  ]) {
    await page.evaluate((value) => {
      window.slow = value
    }, ms)
    await click('health-refresh')
    await id('health-latest')
      .filter({ hasText: ms === 'offline' ? '—' : ms + ' ms' })
      .waitFor()
  }
  assert.ok((await id('health-trace').getAttribute('d')).split('M').length >= 4)
  const shots = new URL('../screenshots/', import.meta.url)
  await mkdir(shots, { recursive: true })
  await page.setViewportSize({ width: 1010, height: 750 })
  await page.mouse.move(1, 1)
  await page.screenshot({ path: fileURLToPath(new URL('health-history.png', shots)) })
  await page.setViewportSize({ width: 680, height: 480 })
  await layout()
  await toggles.nth(1).click()
  assert.equal(await slow.getAttribute('aria-expanded'), 'false')
  assert.equal(await id('health-history').count(), 1)
  assert.equal(await id('health-count').textContent(), '0 次')
  assert.equal(await id('health-trace').count(), 0)
  await toggles.nth(1).click()
  assert.equal(await id('health-history').count(), 0)
  await page.setViewportSize({ width: 810, height: 568 })
  pass('per_server_history_gap_recovery_and_compact_layout')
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
  await page.goto('about:blank')
  await page.goto(entry.href + '#public')
  await id('room').first().waitFor()
  await click('settings')
  await click('updates')
  await layout()
  assert.deepEqual(await calls(), ['status'])
  assert.equal(await id('update-channel').inputValue(), 'stable')
  await id('update-channel').selectOption('preview')
  await page.waitForFunction(() => window.updateChannel === 'preview')
  await click('update-auto-check')
  await id('update-download').waitFor()
  assert.equal((await calls()).includes('download'), false)
  assert.equal(await id('update-auto-install').getAttribute('aria-checked'), 'false')
  await click('update-auto-install')
  await page.getByText('已下载，等空闲时自动安装').waitFor()
  assert.equal(await id('update-auto').getAttribute('aria-checked'), 'true')
  assert.equal((await calls()).includes('install'), false)
  await layout()
  pass('public_check_only_preview_and_defer_install_while_connected')
  await page.goto('about:blank')
  await page.goto(entry.href + '#auto-idle')
  await page.waitForFunction(() => window.calls.includes('install'))
  assert.deepEqual(await calls(), ['status', 'check', 'download', 'install'])
  assert.equal(await page.evaluate(() => window.updateChannel), 'preview')
  pass('public_opt_in_idle_update_rechecks_before_install')
} finally {
  await browser.close()
}
