// Run against the two offline showcase bundles. No real server or native core.
import { chromium } from 'playwright-core'
import { fileURLToPath } from 'node:url'
import assert from 'node:assert/strict'

const browser = await chromium.launch({ channel: 'chrome', headless: true })
try {
  for (const desktop of [true, false]) {
    const name = desktop ? 'desktop' : 'web'
    const entry = new URL(desktop ? '../preview/index.html' : '../../web/preview/index.html', import.meta.url)
    const context = await browser.newContext({
      offline: true, serviceWorkers: 'block', locale: 'zh-CN', reducedMotion: 'reduce',
      viewport: desktop ? {width: 1050, height: 790} : {width: 1350, height: 920},
    })
    const errors = []
    await context.route('**/*', (route) => {
      const url = new URL(route.request().url())
      url.hash = ''
      if (url.href === entry.href || ['data:', 'blob:'].includes(url.protocol)) return route.continue()
      errors.push('unexpected request')
      return route.abort()
    })
    const page = await context.newPage()
    page.setDefaultTimeout(7500)
    page.on('pageerror', (e) => errors.push(e.name))
    const id = (s) => page.getByTestId(s)
    await page.goto(entry.href + (desktop ? '#rooms' : ''))
    if (desktop) {
      await id('room').nth(2).waitFor()
      await id('pick-server').first().click()
      await id('admin-tab').click()
      await id('admin-password').fill('orbit-demo')
      await id('admin-login').click()
      await id('admin-ready').waitFor()
      await id('admin-settings').click()
    } else {
      await page.locator('article').first().waitFor()
      await page.getByRole('button', { name: '全局设置' }).first().click()
    }
    const toggle = page.getByRole('switch', { name: '仅用 TCP 连接中继' })
    const save = desktop ? id('settings-save') : page.getByRole('button', {name: '保存设置'})
    await toggle.waitFor()
    assert.equal(await toggle.getAttribute('aria-checked'), 'false')
    const peers = page.locator('input[aria-label^="中继地址 "]')
    const before = await peers.evaluateAll((inputs) => inputs.map((i) => i.value))
    assert.ok(before.length >= 2)
    await toggle.click()
    assert.equal(await toggle.getAttribute('aria-checked'), 'true')
    await save.click()
    if (desktop) {
      await page.getByText('中继连接方式', { exact: true }).waitFor()
      await id('settings-confirm').click()
      await page.locator('dialog[open]').waitFor({state: 'hidden'})
    }
    await page.waitForFunction((button) => button.disabled, await save.elementHandle())
    await page.getByRole('status').first().waitFor({state: 'hidden'})
    assert.equal(await toggle.getAttribute('aria-checked'), 'true')
    assert.deepEqual(await peers.evaluateAll((inputs) => inputs.map((i) => i.value)), before)
    assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth))
    await page.mouse.move(1, 1)
    await page.evaluate(() => document.fonts.ready)
    await page.screenshot({path: fileURLToPath(new URL('../../deploy/results/v6-relay-' + name + '.png', import.meta.url)), animations: 'disabled'})
    await page.setViewportSize(desktop ? { width: 810, height: 568 } : { width: 375, height: 812 })
    await toggle.scrollIntoViewIfNeeded()
    assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth))
    await toggle.click()
    assert.equal(await toggle.getAttribute('aria-checked'), 'false')
    assert.deepEqual(errors, [])
    console.log('PASS offline', name, 'relay switch, save, address preservation, narrow layout')
    await context.close()
  }
} finally {
  await browser.close()
}
