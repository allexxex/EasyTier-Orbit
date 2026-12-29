// Offline IPC fixture. No downloads, host preferences, shell, or actual core process.
import { chromium } from 'playwright-core'
import assert from 'node:assert/strict'
import { mkdir } from 'node:fs/promises'
import { fileURLToPath } from 'node:url'

const entry = new URL(
  process.argv.includes('--isolated-preview')
    ? '../results/versions-test/index.html'
    : '../preview/index.html',
  import.meta.url,
)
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
  page.setDefaultTimeout(6000)
  page.on('pageerror', (e) => errors.push(e.message))
  await page.addInitScript(() => {
    if (location.protocol !== 'file:') return
    if (location.hash !== '#persist') localStorage.clear()
    if (location.hash === '#installed') localStorage.setItem('orbit.core.auto', 'on')
    if (location.hash === '#connected') {
      localStorage.setItem(
        'orbit.servers.v1',
        JSON.stringify({
          remember: true,
          selected: 'https://fixture.example.test',
          servers: [
            {
              name: 'Fixture',
              device: 'https://fixture.example.test',
              admin: '',
              active: true,
            },
          ],
        }),
      )
    }
    window.isTauri = true
    const official = (version) => ({
      id: 'build-' + version,
      version,
      custom: false,
      digest: (version === '2.7.2' ? 'e0b4c1fd' : 'eb1a8c3f').repeat(8),
    })
    const base = official('2.6.4')
    const next = official('2.7.2')
    const custom = {
      id: 'local-build',
      version: 'custom',
      custom: true,
      digest: '8a6e001b'.repeat(8),
    }
    const status = {
      status: 'ready',
      active: base.id,
      previous: null,
      rollback: false,
      installed: [base],
    }
    if (location.hash === '#damaged') {
      status.status = 'invalid'
      status.active = null
      status.installed = [{ ...next, id: 'damaged' }]
    }
    const release = (version, compatible, size) => ({
      version,
      compatible,
      size,
      digest:
        version === '2.7.2'
          ? 'db80fa6721df18cd2a11df9a9ee5061fc39d6ce2ffca005f213eb2b5d9c8bc95'
          : version === '2.6.4'
            ? '27af91e270e554709b048bd32327fefd2dfce5062ae1e8701af7550c6f525f84'
            : 'aa'.repeat(32),
    })
    const releases = [release('2.7.2', true, 42236689), release('2.6.4', true, 32657720)]
    const hashes = [custom.digest, 'c7c03a87'.repeat(8), 'e5da8447'.repeat(8)]
    window.calls = []
    const callbacks = []
    const events = {}
    window.fireRollback = () => {
      status.active = base.id
      status.previous = null
      status.rollback = true
      events['core-changed']?.({ payload: null })
    }
    window.__TAURI_INTERNALS__ = {
      transformCallback(fn) {
        return callbacks.push(fn) - 1
      },
      async invoke(cmd, args) {
        if (cmd === 'plugin:event|listen') {
          events[args.event] = callbacks[args.handler]
          return 1
        }
        if (cmd === 'tray_profiles') return
        if (cmd === 'service_mode')
          return {
            installed: location.hash === '#installed',
            enabled: false,
            running: false,
            origins: [],
          }
        if (cmd === 'autostart') return false
        if (cmd === 'orbit_update')
          return { configured: false, ready: false, version: null, bytes: 0 }
        if (cmd === 'core_status') return structuredClone(status)
        if (cmd === 'device' && ['resume', 'refresh'].includes(args.action)) {
          return {
            status: 'pending',
            device_id: 'fixture',
            hostname: 'guest',
            rooms: [],
          }
        }
        if (cmd !== 'core_versions') {
          window.calls.push(['unexpected', cmd])
          throw Error('unexpected')
        }
        window.calls.push({ ...args })
        const { action, id } = args
        if (window.fail) {
          const failure = window.fail
          window.fail = ''
          if (failure === 'core_rollback') status.rollback = true
          throw Error(failure)
        }
        if (action === 'list')
          return structuredClone(
            window.unsupported ? [...releases, release('2.5.4', false, 31367687)] : releases,
          )
        if (action === 'preview') {
          if (window.delay) await new Promise((resolve) => (window.finishPick = resolve))
          return { id: 'preview-token', hashes }
        }
        if (action === 'cancel') return
        let selected
        if (action === 'download' && id === next.version) selected = next
        if (action === 'import' && id === 'preview-token') selected = custom
        if (action === 'select') selected = status.installed.find((k) => k.id === id)
        if (action === 'rollback' && id === status.previous)
          selected = status.installed.find((k) => k.id === id)
        if (action === 'remove') {
          if (id === status.active || id === status.previous || id === 'builtin')
            throw Error('core_protected')
          status.installed = status.installed.filter((k) => k.id !== id)
          if (!status.installed.length) status.status = 'missing'
          return structuredClone(status)
        }
        if (!selected) throw Error('core_catalog')
        if (!status.installed.some((k) => k.id === selected.id)) status.installed.push(selected)
        status.previous = status.active
        status.active = selected.id
        status.status = 'ready'
        status.rollback = false
        return structuredClone(status)
      },
    }
  })
  const id = (name) => page.getByTestId(name)
  const click = (name) => id(name).click()
  const calls = () => page.evaluate(() => window.calls)
  const fail = async (code) => page.evaluate((key) => (window.fail = key), code)
  const pass = (name) => {
    assert.deepEqual(errors, [])
    console.log('[Orbit] PASS ' + name)
  }
  const shot = async (name) => {
    await page.setViewportSize({ width: 1000, height: 746 })
    await page.mouse.move(1, 1)
    await page.screenshot({
      path: fileURLToPath(new URL(name + '.png', shots)),
    })
    await page.setViewportSize({ width: 810, height: 568 })
  }
  const layout = async () =>
    assert.ok(
      await page
        .locator('dialog[open]')
        .evaluate(
          (el) =>
            el.scrollWidth <= el.clientWidth && el.getBoundingClientRect().bottom <= innerHeight,
        ),
    )
  const load = async (hash = '') => {
    await page.goto('about:blank')
    await page.goto(entry.href + hash)
    await click('settings')
    await click('core-settings')
    await id('core-state')
      .filter({ hasText: hash === '#damaged' ? '文件异常' : '已就绪' })
      .waitFor()
    if (hash !== '#installed') await click('core-manage')
  }
  await load()
  assert.equal(await id('core-rollback').count(), 0)
  await click('core-catalog')
  assert.equal(await id('core-auto').getAttribute('aria-checked'), 'false')
  assert.deepEqual(await calls(), [])
  await fail('core_catalog')
  await click('core-check-versions')
  await page.getByRole('alert').filter({ hasText: '官方版本' }).waitFor()
  await click('core-check-versions')
  await id('core-version-download').waitFor()
  await layout()
  await shot('core-official-010')
  await page.evaluate(() => (window.unsupported = true))
  await click('core-check-versions')
  assert.equal(await id('core-version-download').count(), 1)
  assert.equal(await id('core-release-row').count(), 3)
  assert.match(await id('core-release-row').first().innerText(), /可更新/)
  assert.match(await id('core-release-row').last().innerText(), /暂不支持/)
  await click('core-version-download')
  await click('core-cancel')
  assert.deepEqual(await calls(), Array(3).fill({ action: 'list', id: '' }))
  await click('core-version-download')
  await click('core-confirm')
  assert.deepEqual((await calls()).at(-1), { action: 'download', id: '2.7.2' })
  const current = (version) =>
    id('core-version')
      .filter({ has: id('core-current'), hasText: version })
      .waitFor()
  await current('2.7.2')
  await shot('core-local-010')
  await click('core-rollback')
  await click('core-confirm')
  await current('2.6.4')
  assert.deepEqual((await calls()).at(-1), {
    action: 'rollback',
    id: 'build-2.6.4',
  })
  await click('core-version-select')
  await fail('core_rollback')
  await click('core-confirm')
  await page.getByRole('alert').filter({ hasText: '已自动回退' }).waitFor()
  await current('2.6.4')
  assert.deepEqual((await calls()).at(-1), {
    action: 'select',
    id: 'build-2.7.2',
  })
  await click('core-version-select')
  await click('core-confirm')
  await current('2.7.2')
  await click('core-rollback')
  const count = (await calls()).length
  await page.evaluate(() => window.fireRollback())
  await id('core-versions').getByText('当前使用 EasyTier 2.6.4').waitFor()
  await click('core-confirm')
  await page.getByRole('alert').filter({ hasText: '版本信息已变化' }).waitFor()
  assert.equal((await calls()).length, count)
  await current('2.6.4')
  await page.getByLabel('返回内核设置').click()
  await id('core-last-rollback').waitFor()
  pass('core_catalog_confirm_only_download_manual_and_runtime_rollback')

  await load('#damaged')
  assert.equal(await id('core-current').count(), 0)
  await id('core-versions')
    .getByText(/内核校验失败/)
    .waitFor()
  assert.equal(await id('core-version-remove').count(), 1)
  await click('core-catalog')
  await click('core-check-versions')
  await id('core-version-download').filter({ hasText: '重新下载' }).click()
  assert.deepEqual(await calls(), [{ action: 'list', id: '' }])
  await click('core-confirm')
  await current('2.7.2')
  assert.deepEqual((await calls()).at(-1), { action: 'download', id: '2.7.2' })
  await click('core-version-remove')
  await click('core-confirm')
  assert.deepEqual((await calls()).at(-1), { action: 'remove', id: 'damaged' })
  await current('2.7.2')
  await load('#damaged')
  await click('core-version-remove')
  await click('core-confirm')
  assert.equal(await id('core-version').count(), 0)
  await page.getByLabel('返回内核设置').click()
  await id('core-state').filter({ hasText: '未导入' }).waitFor()
  pass('damaged_first_version_without_fallback_can_be_downloaded_again_or_removed')

  await load()
  await click('core-custom')
  await id('core-trust').waitFor()
  assert.ok(await id('core-confirm').isDisabled())
  assert.equal(await id('core-hashes').locator('code').count(), 3)
  assert.match(await id('core-hashes').innerText(), /easytier-core\.exe.*Packet\.dll.*wintun\.dll/s)
  assert.match(await id('core-versions').innerText(), /当前用户权限.*网络配置/s)
  await layout()
  await shot('core-custom-010')
  await click('core-cancel')
  assert.deepEqual((await calls()).slice(-2), [
    { action: 'preview', id: '' },
    { action: 'cancel', id: 'preview-token' },
  ])
  await click('core-custom')
  await click('core-trust')
  await fail('core_custom_changed')
  await click('core-confirm')
  await page.getByRole('alert').filter({ hasText: '文件已更改' }).waitFor()
  await current('2.6.4')
  await click('core-custom')
  assert.equal(await id('core-trust').isChecked(), false)
  await click('core-trust')
  await click('core-confirm')
  await current('自定义')
  assert.deepEqual((await calls()).at(-1), {
    action: 'import',
    id: 'preview-token',
  })
  await click('core-rollback')
  await click('core-confirm')
  await current('2.6.4')
  await click('core-rollback')
  assert.ok(await id('core-confirm').isDisabled())
  await click('core-cancel')
  assert.equal(await id('core-version-remove').count(), 0)
  await click('core-catalog')
  await click('core-check-versions')
  await click('core-version-download')
  await click('core-confirm')
  await current('2.7.2')
  assert.equal(await id('core-version-remove').count(), 1)
  await click('core-version-remove')
  assert.match(await id('core-versions').innerText(), /自定义.*保留原始导入文件/s)
  assert.doesNotMatch(await id('core-versions').innerText(), /试运行/)
  assert.equal(await id('core-trust').count(), 0)
  await click('core-cancel')
  assert.equal(await id('core-version').count(), 3)
  await click('core-version-remove')
  await click('core-confirm')
  assert.deepEqual((await calls()).at(-1), {
    action: 'remove',
    id: 'local-build',
  })
  assert.equal(await id('core-version').count(), 2)
  assert.equal(await id('core-version-remove').count(), 0)
  await current('2.7.2')
  await id('core-rollback').filter({ hasText: '2.6.4' }).waitFor()
  pass('remove_only_inactive_cached_build_after_confirmation_without_execution')
  assert.doesNotMatch(
    await page.evaluate(() => JSON.stringify(localStorage)),
    /sha256|[a-f0-9]{32}|preview-token|\.exe|local-build/i,
  )
  pass('custom_three_digests_explicit_trust_changed_source_and_custom_rollback')

  await load()
  await page.evaluate(() => (window.delay = true))
  await click('core-custom')
  await page.waitForFunction(() => !!window.finishPick)
  await page.keyboard.press('Escape')
  await page.evaluate(() => window.finishPick())
  await page.waitForFunction(() => window.calls.at(-1)?.action === 'cancel')
  assert.deepEqual(await calls(), [
    { action: 'preview', id: '' },
    { action: 'cancel', id: 'preview-token' },
  ])
  await load('#connected')
  await id('core-in-use').waitFor()
  assert.ok(await id('core-custom').isDisabled())
  await click('core-catalog')
  await click('core-check-versions')
  await id('core-version-download').waitFor()
  assert.ok(await id('core-version-download').isDisabled())
  assert.deepEqual(await calls(), [{ action: 'list', id: '' }])
  await load('#installed')
  assert.equal(await id('core-manage').count(), 0)
  assert.deepEqual(await calls(), [])
  pass('pending_picker_cancellation_connected_switch_guard_and_managed_edition')

  await page.clock.install({ time: new Date('2026-01-01T00:00:00Z') })
  await load()
  await click('core-catalog')
  await click('core-auto')
  await id('core-version-download').waitFor()
  assert.deepEqual(await calls(), [{ action: 'list', id: '' }])
  await load('#persist')
  await click('core-catalog')
  assert.equal(await id('core-auto').getAttribute('aria-checked'), 'true')
  assert.deepEqual(await calls(), [])
  await page.clock.fastForward(23 * 60 * 60 * 1000)
  assert.deepEqual(await calls(), [])
  await page.clock.fastForward(61 * 60 * 1000)
  await id('core-version-download').waitFor()
  assert.deepEqual(await calls(), [{ action: 'list', id: '' }])
  await click('core-auto')
  await page.clock.fastForward(25 * 60 * 60 * 1000)
  assert.deepEqual(await calls(), [{ action: 'list', id: '' }])
  pass('opt_in_24h_core_checks_persist_across_launch_never_install_and_stop_on_opt_out')
} finally {
  await browser.close()
}
