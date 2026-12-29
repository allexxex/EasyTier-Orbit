// A file-only showcase plus an in-memory IPC host. No OS clipboard, network or tray is touched.
import { chromium } from 'playwright-core'
import assert from 'node:assert/strict'
import { fileURLToPath } from 'node:url'
import { mkdir } from 'node:fs/promises'

const entry = new URL('../preview/index.html', import.meta.url)
const shots = new URL('../screenshots/', import.meta.url)
await mkdir(shots, { recursive: true })
const browser = await chromium.launch({ channel: 'chrome', headless: true })
try {
  const errors = []
  const context = await browser.newContext({
    viewport: { width: 990, height: 710 },
    locale: 'zh-CN',
    offline: true,
    serviceWorkers: 'block',
    reducedMotion: 'reduce',
  })
  await context.route('**/*', (route) => {
    const u = new URL(route.request().url())
    u.hash = ''
    if (u.href === entry.href || ['data:', 'blob:'].includes(u.protocol)) return route.continue()
    errors.push('unexpected request')
    return route.abort()
  })
  await context.routeWebSocket(/.*/, (socket) => {
    errors.push('unexpected socket')
    return socket.close()
  })
  const page = await context.newPage()
  page.setDefaultTimeout(5000)
  page.on('pageerror', (e) => errors.push(e.message.slice(0, 100)))
  const id = (key) => page.getByTestId(key)
  const click = (key) => id(key).click()
  const snap = async (name) => {
    await page.mouse.move(1, 1)
    await page.screenshot({ path: fileURLToPath(new URL(name + '.png', shots)) })
  }
  const pass = (name) => {
    assert.deepEqual(errors, [])
    console.log('[Orbit] PASS ' + name)
  }
  await page.addInitScript(() => {
    Object.defineProperty(navigator, 'clipboard', {
      value: {
        writeText: async (text) => {
          window.copied = text
        },
      },
    })
  })
  await page.goto(entry.href)
  await click('invite-open')
  for (const bad of [
    'http://127.0.0.1/invite#ORBIT4',
    'https://user@play.example.test/invite#ABCDEF',
    'https://play.example.test/../invite#ORBIT4',
    'https://play.example.test/invite?password=x#ABCDEF',
    'https://play.example.test/invite#ORBIT4&password=x',
    'https://example.test./invite#ABCDEF',
    'https://play.example.test/invite#ORBIT',
    'https://play.example.test:0/invite#ORBIT4',
    'https://' + 'a'.repeat(1019) + '/invite#ORBIT4',
  ]) {
    await id('invite-input').fill(bad)
    assert.equal(await id('invite-preview').count(), 0)
    assert.ok(await id('invite-confirm').isDisabled())
  }
  const link = 'https://protected.example.test/invite#orbit4'
  await id('invite-input').fill(link)
  await id('invite-preview').waitFor()
  await snap('invite-09')
  await click('invite-confirm')
  assert.equal(await id('address').inputValue(), 'https://protected.example.test')
  assert.equal(await id('code').count(), 0)
  await click('connect')
  await id('registration').waitFor()
  assert.equal(await id('code').count(), 0)
  assert.equal(await id('join-open').count(), 0)
  await id('registration').fill('orbit-demo')
  await click('connect')
  await id('code').waitFor()
  assert.equal(await id('code').inputValue(), 'ORBIT4')
  assert.equal(await id('password').inputValue(), '')
  assert.equal(await id('room').count(), 0)
  assert.ok(await id('join-submit').isEnabled())
  await click('join-submit')
  await id('room').filter({ hasText: '沙丘探险' }).waitFor()
  assert.equal(await id('room').count(), 1)
  await click('invite-open')
  await id('invite-input').fill('https://protected.example.test/invite#ORBIT1')
  await click('invite-confirm')
  await id('code').waitFor()
  assert.equal(await id('code').inputValue(), 'ORBIT1')
  await click('join-submit')
  await page.locator('dialog[open] [role="alert"]').waitFor()
  assert.equal(await id('room').count(), 1)
  pass('invite_requires_registration_and_confirmation_and_respects_room_mode')
  await page.goto('about:blank')
  await page.goto(entry.href + '#admin')
  await id('admin-password').fill('orbit-demo')
  await click('admin-login')
  await id('admin-ready').waitFor()
  await id('room-members').first().click()
  await click('share-room')
  await page.waitForFunction(() => !!window.copied)
  assert.match(
    await page.evaluate(() => window.copied),
    /^https:\/\/play\.example\.test\/invite#ORBIT[1-4]$/,
  )
  pass('desktop_invitation_uses_device_origin_without_password')

  await page.addInitScript(() => {
    if (location.protocol !== 'file:') return
    window.isTauri = true
    const servers = ['game', 'team'].map((name, i) => ({
      name: i ? '朋友小队' : '周末游戏',
      device: 'https://' + name + '.example.test',
      admin: '',
      active: true,
    }))
    localStorage.setItem('orbit.servers.v1', JSON.stringify({ servers, remember: true }))
    window.calls = []
    const events = {}
    const callbacks = []
    window.fire = (payload) => events['tray-target']({ payload })
    window.__TAURI_INTERNALS__ = {
      transformCallback: (fn) => callbacks.push(fn) - 1,
      invoke: async (cmd, args) => {
        if (cmd === 'plugin:event|listen') {
          events[args.event] = callbacks[args.handler]
          return args.handler
        }
        if (cmd === 'core_status') return 'ready'
        if (cmd === 'autostart') return false
        if (cmd === 'orbit_update')
          return { configured: false, version: null, ready: false, bytes: 0 }
        if (cmd === 'service_mode')
          return { installed: false, enabled: false, running: false, recovering: 0, origins: [] }
        if (cmd === 'tray_profiles') {
          window.tray = JSON.parse(JSON.stringify(args))
          return
        }
        if (cmd === 'network_check') {
          window.calls.push([cmd, args])
          return {
            core: 'ready',
            elevated: true,
            expected: 2,
            matched: 2,
            overlap: false,
            endpoint: 'ready',
          }
        }
        if (cmd === 'device') {
          window.calls.push([cmd, args.action, args.base])
          if (args.action === 'disconnect') return null
          const second = args.base === servers[1].device
          const prefix = second ? '10.63.3.' : '10.42.2.'
          const members = [
            { hostname: 'Orbit', self: true, role: 'owner' },
            { hostname: 'Mika', connection: 'direct', link_latency_ms: 0.4 },
            { hostname: 'Aurora', connection: 'relay', relay_index: 2, link_latency_ms: 28.2 },
            { hostname: 'Rin' },
          ].map((m, i) => ({ role: 'member', online: true, virtual_ip: prefix + (i + 1), ...m }))
          return {
            status: 'approved',
            device_id: 'fixture',
            hostname: 'Orbit',
            rooms: [
              {
                status: 'running',
                enabled: true,
                room_enabled: true,
                room_id: second ? 'team' : 'game',
                name: second ? '山谷营地' : '周末生存服',
                type: 'game',
                role: 'owner',
                cover: 'forest',
                instance_id: 'fixture',
                virtual_ip: prefix + '1',
                online_members: 4,
                latency_ms: 0.4,
                members,
              },
            ],
          }
        }
        throw Error('unsupported test command')
      },
    }
  })
  await page.goto('about:blank')
  await page.goto(entry.href)
  await id('room').filter({ hasText: '周末生存服' }).waitFor()
  await page.waitForFunction(
    () => window.tray?.rows.filter((r) => r.state === 'online').length === 2,
  )
  const initial = await page.evaluate(() => window.tray)
  assert.doesNotMatch(JSON.stringify(initial), /https|example|address|device|room_id|10\./)
  await click('detail')
  const links = id('member-link')
  await links.last().waitFor()
  assert.equal(await links.count(), 3)
  assert.match(await links.nth(0).innerText(), /P2P 直连.*直连 RTT < 1 ms/)
  assert.match(await links.nth(1).innerText(), /经中继 #2.*首跳 RTT 28 ms/)
  assert.equal((await links.nth(2).innerText()).trim(), '路径未知')
  await snap('connection-09')
  await page.keyboard.press('Escape')
  pass('peer_path_direct_first_hop_and_unknown_are_distinct')
  const fire = (action, generation, index) =>
    page.evaluate((args) => window.fire(args), [action, generation, index])
  await fire('pick', initial.generation, 1)
  await id('room').filter({ hasText: '山谷营地' }).waitFor()
  await page.waitForFunction(() => window.tray.rows[1].current)
  const latest = await page.evaluate(() => window.tray.generation)
  assert.ok(latest > initial.generation)
  await fire('stop', initial.generation, 0)
  assert.equal(
    await page.evaluate(() => window.calls.filter((c) => c[1] === 'disconnect').length),
    0,
  )
  await click('settings')
  await click('diagnostics')
  const checks = () => page.evaluate(() => window.calls.filter((c) => c[0] === 'network_check'))
  assert.deepEqual(await checks(), [])
  await click('self-check')
  await id('self-check-result').waitFor()
  assert.match(
    await id('self-check-result').innerText(),
    /匹配 2 \/ 2 个房间地址.*未发现重叠.*可访问/s,
  )
  assert.deepEqual(await checks(), [
    ['network_check', { base: 'https://team.example.test', rooms: ['10.42.2.1', '10.63.3.1'] }],
  ])
  await snap('network-check-09')
  await page.setViewportSize({ width: 810, height: 568 })
  assert.ok(
    await page
      .locator('dialog[open]')
      .evaluate(
        (el) =>
          el.scrollWidth <= el.clientWidth && el.getBoundingClientRect().bottom <= innerHeight,
      ),
  )
  await page.keyboard.press('Escape')
  pass('on_demand_check_only_uses_selected_endpoint_and_expected_ips')
  await fire('stop', latest, 1)
  await page.waitForFunction(() => !window.tray.rows[1].active)
  const state = await page.evaluate(() => ({
    calls: window.calls.filter((c) => c[1] === 'disconnect'),
    tray: window.tray,
    saved: JSON.parse(localStorage.getItem('orbit.servers.v1')),
  }))
  assert.deepEqual(state.calls, [['device', 'disconnect', 'https://team.example.test']])
  assert.deepEqual(
    state.saved.servers.map((s) => s.active),
    [true, false],
  )
  assert.equal(state.tray.rows[0].state, 'online')
  pass('tray_ignores_stale_items_and_disconnects_only_the_selected_server')
} finally {
  await browser.close()
}
