// No network access. Exercise the same Vue components as the desktop build.
import { chromium } from 'playwright-core'
import { fileURLToPath } from 'node:url'
import assert from 'node:assert/strict'
const entry = new URL('../preview/index.html', import.meta.url)
const browser = await chromium.launch({ channel: 'chrome', headless: true })
const desktop = { width: 1010, height: 696 }
const context = await browser.newContext({
  viewport: desktop,
  locale: 'zh-CN',
  offline: true,
  reducedMotion: 'reduce',
  serviceWorkers: 'block',
})
const page = await context.newPage()
page.setDefaultTimeout(5500)
const id = (n) => page.getByTestId(n)
const click = async (n) => id(n).click()
const errors = []
const pass = (n) => {
  assert.deepEqual(errors, [])
  console.log('[Orbit] PASS ' + n)
}
page.on('pageerror', (e) => errors.push(e.message.slice(0, 110)))
await context.route('**/*', (route) => {
  const url = new URL(route.request().url())
  url.hash = ''
  if (url.href === entry.href || ['data:', 'blob:'].includes(url.protocol)) return route.continue()
  errors.push('unexpected network request')
  return route.abort()
})
async function capture(name) {
  await page.mouse.move(1, 1)
  await page.getByRole('status').waitFor({ state: 'hidden' })
  await page.evaluate(() => document.fonts.ready)
  for (const size of [{ width: 810, height: 568 }, { width: 950, height: 628 }, desktop]) {
    await page.setViewportSize(size)
    await page.evaluate(
      () => new Promise((resolve) => requestAnimationFrame(() => requestAnimationFrame(resolve))),
    )
    const broken = await page.evaluate(() =>
      Array.from(
        document.querySelectorAll(
          'html,body,.titlebar,.layout,main,.page,[data-panel],dialog[open],[data-testid=admin-room],[data-testid=room]',
        ),
      )
        .filter((e) => e.clientWidth && e.scrollWidth > e.clientWidth + 1)
        .map((e) => [e.tagName, e.className, e.clientWidth, e.scrollWidth]),
    )
    assert.deepEqual(broken, [], name + ' at ' + size.width + ' ' + JSON.stringify(broken))
  }
  assert.equal(
    await page.locator('input[type=password]').evaluateAll((items) => items.some((el) => !!el.value)),
    false,
  )
  await page.screenshot({
    path: fileURLToPath(new URL('../screenshots/' + name + '.png', import.meta.url)),
    animations: 'disabled',
    caret: 'hide',
  })
}
const pick = async (n) => id('pick-server').nth(n).click()
async function login() {
  await click('admin-tab')
  await id('admin-password').fill('orbit-demo')
  await click('admin-login')
  await id('admin-ready').waitFor()
  assert.equal(await page.locator('iframe').count(), 0)
}
try {
  await page.goto(entry.href + '#rooms')
  await id('room').nth(2).waitFor()
  await page.getByText('2 / 3 台已连接', { exact: false }).first().waitFor()
  await capture('overview')
  await pick(1)
  assert.equal(await id('room').count(), 1)
  await pick(0)
  assert.equal(await id('room').count(), 3)
  await pick(2)
  assert.equal(await id('admin-tab').count(), 0)
  assert.equal(await id('join-open').count(), 0)
  await pick(0)
  pass('parallel_profiles_and_gated_admin')
  await click('add-server')
  await id('server-name').fill('新服务器')
  await id('server-address').fill('https://PLAY.example.test:443/')
  await click('server-save')
  await page.getByRole('alert').waitFor()
  assert.equal(await id('server-row').count(), 3)
  await id('server-address').fill('https://new.example.test')
  await id('admin-address').fill('https://admin.new.example.test')
  await click('server-save')
  await id('join-open').waitFor()
  await click('join-open')
  await id('code').fill('ORBIT1')
  await id('password').fill('orbit-demo')
  await click('join-submit')
  await page
    .getByText(/房间网段重叠/)
    .first()
    .waitFor()
  pass('overlap_warning')
  await id('edit-server').last().click()
  assert.ok(await id('server-address').isDisabled())
  await id('server-name').fill('服务器四')
  await click('server-save')
  await id('server-row').filter({ hasText: '服务器四' }).waitFor()
  await id('edit-server').last().click()
  await click('server-stop')
  await id('address').waitFor()
  await click('connect')
  await id('room').first().waitFor()
  pass('stop_and_reconnect_from_profile')
  await id('edit-server').last().click()
  await click('server-remove')
  await click('confirm-remove')
  await id('server-row').nth(3).waitFor({ state: 'detached' })
  await page.getByText('2 / 3 台已连接', { exact: false }).first().waitFor()
  pass('add_rename_deduplicate_remove_independently')
  await pick(0)
  await click('admin-tab')
  await id('admin-password').fill('wrong-demo')
  await click('admin-login')
  await page.getByRole('alert').waitFor()
  assert.equal(await id('admin-password').inputValue(), '')
  await login()
  await capture('admin-rooms')
  pass('native_login_and_rooms')
  await click('room-create')
  await id('room-name').fill('桌面房间测试')
  await click('room-save')
  const added = id('admin-room').filter({ hasText: '桌面房间测试' })
  await added.waitFor()
  await added.getByTestId('room-members').click()
  await id('room-add-device').selectOption('d0')
  await click('room-add')
  await id('room-role').waitFor()
  await click('room-back')
  await click('admin-devices')
  await id('device-row').first().waitFor()
  await capture('admin-devices')
  await id('device-row').first().click()
  await id('device-note').fill('我的测试设备')
  await click('device-confirm')
  await id('device-row').filter({ hasText: '我的测试设备' }).waitFor()
  pass('create_assign_and_edit_device')
  await click('admin-settings')
  await id('settings-subnet').waitFor()
  await capture('admin-settings')
  await click('settings-password-toggle')
  await id('settings-password').fill('example-only')
  await click('settings-confirm')
  await id('settings-password-change').waitFor()
  await click('admin-audit')
  await id('audit-entry').first().waitFor()
  await capture('admin-audit')
  pass('settings_and_audit')
  await pick(1)
  assert.equal(await id('admin-ready').count(), 0)
  await id('admin-password').waitFor()
  await login()
  assert.equal(await added.count(), 0)
  assert.equal(await id('device-row').filter({ hasText: '我的测试设备' }).count(), 0)
  await click('admin-devices')
  await id('device-row').first().waitFor()
  assert.equal(await id('device-row').filter({ hasText: '我的测试设备' }).count(), 0)
  await click('admin-lock')
  await pick(0)
  await id('room').filter({ hasText: '桌面房间测试' }).waitFor()
  await click('admin-tab')
  await id('admin-password').waitFor()
  assert.equal(await id('admin-password').inputValue(), '')
  await click('rooms-tab')
  pass('admin_scope_lock_and_sync')
  await page.setViewportSize({ width: 810, height: 568 })
  await click('switch-server')
  await page.locator('dialog[open]').getByTestId('pick-server').nth(1).click()
  assert.equal(await id('room').count(), 1)
  await click('settings')
  await click('disconnect')
  await id('address').waitFor()
  await click('switch-server')
  await page.locator('dialog[open]').getByTestId('pick-server').first().click()
  assert.equal(await id('room').count(), 4)
  pass('compact_switch_and_single_disconnect')
  await page.setViewportSize(desktop)
  await page.reload()
  await id('room').nth(2).waitFor()
  await click('add-server')
  await id('server-name').fill('仅管理')
  await id('admin-address').fill('https://admin.example.test')
  await click('server-save')
  await id('admin-password').waitFor()
  await login()
  await click('admin-lock')
  assert.equal(await id('join-open').count(), 0)
  pass('admin_only_profile')
} catch (e) {
  console.error(String(e).slice(0, 480), errors)
  process.exitCode = 1
} finally {
  await browser.close()
}
