// Showcase only. Exercise the settings UI with HTTP blocked and no native side effects.
import { chromium } from 'playwright-core'
import assert from 'node:assert/strict'

const entry = new URL(
  process.argv.includes('--isolated-preview')
    ? '../results/relay-monitor-ui/index.html'
    : '../preview/index.html',
  import.meta.url,
)
const browser = await chromium.launch({ channel: 'chrome', headless: true })
try {
  const context = await browser.newContext({
    viewport: { width: 1010, height: 696 },
    locale: 'zh-CN',
    offline: true,
    serviceWorkers: 'block',
    reducedMotion: 'reduce',
  })
  const errors = []
  await context.route('**/*', (route) => {
    const url = new URL(route.request().url())
    url.hash = ''
    if (url.href === entry.href || ['blob:', 'data:'].includes(url.protocol))
      return route.continue()
    errors.push('unexpected request')
    return route.abort()
  })
  const page = await context.newPage()
  page.setDefaultTimeout(6000)
  page.on('pageerror', (error) => errors.push(error.message.slice(0, 100)))
  const id = (key) => page.getByTestId(key)
  const button = (name) => page.getByRole('button', { name, exact: true })
  const rows = id('relay-row')
  const actions = id('relay-maintenance')
  const confirm = id('settings-confirm')
  const dialog = page.locator('dialog[open]')
  await page.goto(entry.href + '#admin')
  await id('admin-password').fill('orbit-demo')
  await id('admin-login').click()
  await id('admin-ready').waitFor()
  await id('admin-settings').click()
  await rows.nth(1).waitFor()
  assert.equal(await rows.count(), 2)
  assert.match(
    await rows.first().innerText(),
    /已观测.*平均链路 RTT 18.4 ms.*观测连接 3.*房间引用 4/s,
  )
  assert.match(await rows.last().innerText(), /暂无观测.*平均链路 RTT —.*观测连接 0/s)
  await actions.first().click()
  await dialog.waitFor()
  assert.match(await dialog.innerText(), /relay-a\.example\.test:11010.*已有房间保持不变/s)
  await button('取消').click()
  await dialog.waitFor({ state: 'detached' })
  assert.equal(await button('退出维护').count(), 0)
  const peers = id('settings-peer')
  await peers.first().fill('tcp://other.example.test:11010')
  assert.ok(await actions.first().isDisabled())
  await button('撤销更改').click()
  await actions.first().click()
  await confirm.click()
  await button('退出维护').waitFor()
  assert.match(await rows.first().innerText(), /维护中.*房间引用 4/s)
  assert.ok(await actions.last().isDisabled())
  await actions.first().click()
  await button('确认退出维护').click()
  await button('退出维护').waitFor({ state: 'detached' })
  assert.ok(await actions.last().isEnabled())
  console.log('PASS relay metrics, cancel, unsaved defaults, last relay and maintenance recovery')

  // IPv6 host with two forwarded ports and a TCP/UDP pair must yield exactly two controls.
  const host = '[2001:db8::1234]'
  await peers.first().fill('tcp://' + host + ':11010')
  await peers.last().fill('tcp://' + host + ':11011')
  await id('settings-add-peer').click()
  await peers.nth(2).fill('udp://' + host + ':11010')
  await id('settings-save').click()
  await confirm.click()
  await rows.filter({ hasText: host + ':11011' }).waitFor()
  assert.equal(await rows.count(), 2)
  await actions.first().click()
  await confirm.click()
  await button('退出维护').waitFor()
  assert.match(await rows.first().innerText(), /:11010.*维护中.*房间引用 0/s)
  assert.ok(await actions.last().isDisabled())
  for (const viewport of [
    { width: 810, height: 568 },
    { width: 1010, height: 696 },
  ]) {
    await page.setViewportSize(viewport)
    assert.equal(
      await rows.evaluateAll((nodes) => nodes.every((n) => n.scrollWidth <= n.clientWidth + 1)),
      true,
    )
  }
  await button('删除中继节点 2').click()
  await id('settings-save').click()
  await confirm.click()
  await dialog.getByRole('alert').filter({ hasText: '至少保留一台' }).waitFor()
  await button('取消').click()
  await button('撤销更改').click()
  assert.equal(await peers.count(), 3)
  assert.equal(await rows.count(), 2)
  assert.deepEqual(errors, [])
  console.log(
    'PASS dual-protocol addressing, IPv6, port separation, narrow layout and safe peer removal',
  )
} finally {
  await browser.close()
}
