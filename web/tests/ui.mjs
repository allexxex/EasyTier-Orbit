// Uses a new browser profile and the M1 disposable loopback lab, never a supplied endpoint.
import { chromium } from 'playwright-core'
import { spawn } from 'node:child_process'
import { randomBytes } from 'node:crypto'
import { createInterface } from 'node:readline'
import { fileURLToPath } from 'node:url'
import { once } from 'node:events'
import { writeFileSync } from 'node:fs'
import assert from 'node:assert/strict'

const lab = process.argv.includes('--lab'),
  shots = process.argv.includes('--shots')
const local = fileURLToPath(new URL('../../backend/', import.meta.url))
const disposable = randomBytes(18).toString('hex')
const browser = await chromium.launch({
  channel: process.env.UI_BROWSER || 'chrome',
  args: ['--disable-lcd-text'],
})
let child,
  exited,
  step = 'prepare',
  base,
  failures = [],
  injected = 0
const start = Date.now(),
  checks = []
function pass(s) {
  checks.push(s)
  console.log('PASS', s)
}
async function prepare() {
  if (!lab) return new URL('../preview/index.html', import.meta.url).href
  child = spawn(process.execPath, ['tests/live.mjs', '--lab'], {
    cwd: local,
    windowsHide: true,
    env: { ...process.env, ROOMS_LAB_PASSWORD: disposable },
    stdio: ['pipe', 'pipe', 'inherit'],
  })
  child.stdin.on('error', () => {})
  exited = once(child, 'exit')
  let deviceBase
  for await (const line of createInterface({ input: child.stdout })) {
    const device = line.match(/^Temporary device API: (http:\/\/127\.0\.0\.1:\d+)$/)
    if (device) deviceBase = device[1]
    const match = line.match(/^Temporary lab API: (http:\/\/127\.0\.0\.1:\d+) /)
    if (match) {
      assert.ok(deviceBase && deviceBase !== match[1])
      const res = await fetch(deviceBase + '/api/register', {
        method: 'POST',
        redirect: 'error',
        signal: AbortSignal.timeout(5500),
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ hostname: 'spare-laptop', platform: 'Windows 11' }),
      })
      assert.equal(res.status, 201)
      return match[1]
    }
    if (line.startsWith('PASS ')) console.log(line)
  }
  throw Error('lab start')
}
const page = await browser.newPage({
  viewport: { width: 1440, height: 940 },
  locale: 'zh-CN',
  reducedMotion: 'reduce',
})
page.setDefaultTimeout(6500)
page.on('pageerror', () => failures.push('uncaught exception'))
// The workstation's web protection may insert a third-party script into local HTTP.
// Never allow its traffic. Still fail on every other unexpected origin or page error.
const protection = 'gc.kis.v2.scr.kaspersky-labs.com'
page.on('console', (msg) => {
  if (msg.type() !== 'error') return
  if (lab && (msg.text().includes(protection) || msg.location().url.includes(protection))) return
  if (lab && msg.location().url === base + '/api/admin/login' && msg.text().includes('401')) return
  failures.push('unexpected console error')
})
await page.route(/^https?:/, (route) => {
  const url = new URL(route.request().url())
  if (lab && url.origin === base) return route.continue()
  if (lab && url.hostname === protection) injected++
  else failures.push('blocked request ' + url.hostname)
  return route.abort()
})
const css = (s) => page.locator(s)
const btn = (name, scope = page) => scope.getByRole('button', { name, exact: true })
const text = (s, scope = page) => scope.getByText(s, { exact: true })
const click = (name, scope = page) => btn(name, scope).click()
const card = (name) => css('article').filter({ has: text(name) })
const dev = (name) => css('.device').filter({ hasText: name })
const modal = css('.shade:not(.side)')
const detail = css('.side')
const fill = (label, value) => modal.getByLabel(label, { exact: true }).fill(value)
async function confirm(label = '保存更改') {
  await click(label, modal)
  await modal.waitFor({ state: 'hidden' })
}
async function picture(name) {
  if (!shots || lab) return
  await page.mouse.move(1, 1)
  await page.evaluate(async () => {
    await document.fonts.ready
    await Promise.all([...document.images].map((i) => i.decode()))
  })
  await page.screenshot({
    style: '.toast{display:none}',
    path: fileURLToPath(new URL('../screenshots/' + name + '.png', import.meta.url)),
  })
}
async function stable(width, height) {
  await page.setViewportSize({ width, height })
  assert.equal(
    await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth),
    true,
    'overflow ' + width
  )
}
async function verifyOfflineInvites() {
  step = 'offline invite validation'
  // Give the local showcase an HTTPS admin origin so that the same-origin check runs too.
  // The page and clipboard are both local fixtures. Never contact the host or touch the OS clipboard.
  const admin = 'https://console.example.test/'
  await page.context().setOffline(true)
  await page.route(admin, (route) => route.fulfill({ path: fileURLToPath(base), contentType: 'text/html' }))
  await page.addInitScript(() => {
    window.copies = []
    Object.defineProperty(navigator, 'clipboard', {
      value: {
        async writeText(value) {
          if (window.denyCopy) throw new DOMException('Denied', 'NotAllowedError')
          window.copies.push(value)
        },
      },
    })
  })
  await page.goto(admin)
  const share = detail.getByTestId('invite-share')
  const entry = detail.getByLabel('邀请使用的设备接入地址', { exact: true })
  const link = detail.getByLabel('邀请链接', { exact: true })
  const copy = detail.getByTestId('copy-invite')
  const copies = () => page.evaluate(() => window.copies)
  for (const name of ['私人网络', '落日小队']) {
    await card(name).click()
    await detail.getByRole('heading', { name, exact: true }).waitFor()
    assert.equal(await share.count(), 0)
    await click('关闭详情')
  }
  const protectedRoom = '方块生存服'
  await card(protectedRoom).click()
  await share.click()
  assert.equal(await entry.inputValue(), '')
  assert.equal(await copy.count(), 0)
  const code = (await card(protectedRoom).locator('.code').innerText()).trim()
  assert.match(code, /^[A-Z0-9]{6}$/)
  await entry.fill('https://device.example.test:8443')
  await copy.waitFor()
  for (const invalid of [
    admin,
    'https://CONSOLE.example.test:443',
    'https://console.example.test.',
    'https://device.example.test.:8443',
    'https://' + 'dev.'.repeat(260) + 'example.test',
    'https://' + '测.'.repeat(140) + 'example.test', // IDNA normalization pushes the origin over 1024.
    'http://device.example.test',
    'udp://device.example.test:22020/admin',
    'https://user@device.example.test',
    'https://device.example.test/api',
    'https://device.example.test?token=demo',
    'https://device.example.test#demo',
    'https://device.example.test:0',
    'https://device.example.test:65536',
    'https://device.example.test:',
    'https://device.example.test\\path',
    'https://device%2eexample.test',
  ]) {
    await entry.fill(invalid)
    await detail.getByText(/请填写独立的 HTTPS 设备接入地址/).waitFor()
    assert.equal(await link.count(), 0)
    assert.equal(await copy.count(), 0)
  }
  assert.deepEqual(await copies(), [])
  await entry.fill('  https://DEVICE.example.test:8443/  ')
  const expected = 'https://device.example.test:8443/invite#' + code
  assert.equal(await link.inputValue(), expected)
  assert.notEqual(await link.getAttribute('readonly'), null)
  await copy.click()
  await css('.toast').filter({ hasText: '已复制邀请链接' }).waitFor()
  assert.deepEqual(await copies(), [expected])
  await page.evaluate(() => (window.denyCopy = true))
  await copy.click()
  await css('.toast').filter({ hasText: '手动复制' }).waitFor()
  await link.focus()
  assert.equal(
    await link.evaluate((input) => input.value.slice(input.selectionStart, input.selectionEnd)),
    expected
  )
  assert.deepEqual(await copies(), [expected])
  await page.evaluate(() => (window.denyCopy = false))
  await click('关闭详情')
  pass('offline invite validation, admin origin rejection, exact clipboard content and manual fallback')

  step = 'offline code-only creation and invitation'
  const name = '免密邀请测试'
  await click('创建房间')
  await modal.getByTestId('subnet-hint').filter({ hasText: /网页无法检查本机网络/ }).waitFor()
  await fill('房间名称', name)
  const toggle = modal.getByRole('switch', { name: '允许通过房间号加入' })
  assert.equal(await toggle.isChecked(), false)
  await toggle.click()
  const mode = modal.getByLabel('加入方式', { exact: true })
  const password = modal.getByLabel('房间密码', { exact: true })
  assert.equal(await mode.locator('option:checked').textContent(), '房间号和密码')
  await password.fill('discard-this-demo-value')
  await mode.selectOption({ label: '仅凭房间号' })
  assert.equal(await password.count(), 0)
  await mode.selectOption({ label: '房间号和密码' })
  assert.equal(await password.inputValue(), '')
  await mode.selectOption({ label: '仅凭房间号' })
  await confirm('创建房间')
  await card(name).click()
  await detail.getByText(/仅凭房间号加入/).waitFor()
  const openCode = (await card(name).locator('.code').innerText()).trim()
  assert.notEqual(openCode, code)
  await share.click()
  assert.equal(await entry.inputValue(), '')
  await entry.fill('https://[2001:db8::1]:8443/')
  await stable(320, 675)
  await copy.click()
  assert.deepEqual(await copies(), [expected, 'https://[2001:db8::1]:8443/invite#' + openCode])
  await stable(1440, 940)
  await click('暂停房间', detail)
  await confirm('确认暂停房间')
  await text('已暂停', detail).waitFor()
  assert.equal(await share.count(), 0)
  assert.equal(await copy.count(), 0)
  await click('启用房间', detail)
  await confirm('确认启用房间')
  await share.waitFor()
  await click('编辑房间', detail)
  assert.equal(await mode.locator('option:checked').textContent(), '仅凭房间号')
  await toggle.click()
  await confirm()
  await detail.getByText(/仅管理员分配/).waitFor()
  assert.equal(await share.count(), 0)
  assert.equal(await copy.count(), 0)
  pass('explicit code-only creation, password clearing, IPv6 invitation, pause and self-join disable')
}
async function verify() {
  step = 'entry'
  base = await prepare()
  const res = await page.goto(base)
  if (lab) {
    assert.match(res.headers()['content-security-policy'], /frame-ancestors 'none'/)
    assert.equal((await fetch(base + '/api/admin/rooms')).status, 401)
    await page.getByPlaceholder('管理员密码').fill(randomBytes(16).toString('hex'))
    await click('登录')
    await text('管理员密码不正确').waitFor()
    assert.equal(await css('article').count(), 0)
    pass('protected API and incorrect password rejection')
    await page.getByPlaceholder('管理员密码').fill(disposable)
    await click('登录')
  }
  await css('article').first().waitFor()
  assert.equal(await css('article').count(), lab ? 2 : 4)
  const host = lab ? 'live-owner' : '小林的笔记本',
    guest = lab ? 'live-guest' : 'Yuki-PC',
    spare = lab ? 'spare-laptop' : '阿森的 iPad'
  const first = lab ? 'A' : '方块生存服'
  await picture('rooms')
  pass(lab ? 'embedded home & authenticated login' : 'single file offline entry')
  step = 'details'
  await card(first).click()
  await css('.member:not(.headings)').first().waitFor()
  assert.equal(await css('.member:not(.headings)').count(), lab ? 2 : 5)
  if (lab) await css('.member:not(.headings)').filter({ hasText: 'ms' }).first().waitFor({ timeout: 28000 })
  await picture('members')
  await click('全部结果')
  await modal.locator('.picker button').first().waitFor()
  await click('关闭', modal)
  await click('关闭详情')
  pass('members, link latency & delivery')
  step = 'responsive'
  for (const size of [
    [1280, 800],
    [1024, 768],
    [820, 1180],
    [390, 844],
    [320, 675],
  ])
    await stable(...size)
  await stable(390, 844)
  await picture('mobile')
  await card(first).click()
  await stable(390, 844)
  await click('关闭详情')
  await click('列表视图')
  await stable(390, 844)
  await click('卡片视图')
  await stable(1440, 940)
  await css('.pool input').fill(spare)
  assert.equal(await css('.device').count(), 1)
  await click('清除搜索')
  await css('.pool-tabs button').nth(1).click()
  await dev(spare).waitFor()
  await click('全部', css('.pool'))
  pass('responsive layouts, search & pending filter')
  step = 'edit device'
  await click(spare + ' 设备设置')
  await fill('设备备注', '测试设备')
  await confirm()
  await dev('测试设备').waitFor()
  await click('全局设置')
  await page.getByLabel('管理权限 测试设备').click()
  await confirm('确认设为管理员设备')
  await css('[role=switch][aria-checked=true]').first().waitFor()
  step = 'settings'
  if (!lab) {
    const rows = page.getByTestId('relay-row')
    const maintenance = page.getByTestId('relay-maintenance')
    await rows.nth(1).waitFor()
    assert.equal(await rows.count(), 2) // TCP and UDP on the same endpoint are grouped.
    assert.match(await rows.first().innerText(), /已观测.*平均链路 RTT 18.4 ms.*观测连接 3.*房间引用 4/s)
    assert.match(await rows.last().innerText(), /暂无观测.*平均链路 RTT —.*观测连接 0/s)
    await maintenance.first().click()
    await stable(320, 675)
    await click('取消', rows.first())
    assert.equal(await btn('退出维护').count(), 0)
    await stable(1440, 940)
    const peer = page.getByLabel('中继地址 1', { exact: true })
    await peer.fill('tcp://other.example.test:11010')
    assert.ok(await maintenance.first().isDisabled())
    await click('重新载入')
    await maintenance.first().click()
    await click('确认进入维护')
    await btn('退出维护').waitFor()
    assert.match(await rows.first().innerText(), /维护中.*房间引用 4/s)
    assert.ok(await maintenance.last().isDisabled())
    await click('退出维护')
    await click('确认退出维护')
    await btn('退出维护').waitFor({ state: 'detached' })
    assert.ok(await maintenance.last().isEnabled())
    pass('relay observations, grouped endpoints, guarded maintenance & resume')
  }
  const registrationSwitch = page.getByRole('switch', { name: '报到密码', exact: true })
  const registrationField = page.getByLabel('新报到密码', { exact: true })
  assert.equal(await registrationSwitch.getAttribute('aria-checked'), 'false')
  await registrationSwitch.click()
  await registrationField.waitFor()
  await stable(320, 675)
  await stable(1440, 940)
  assert.equal(await registrationField.inputValue(), '')
  await picture('registration')
  for (const invalid of ['short', '测'.repeat(25), ' '.repeat(6)]) {
    await registrationField.fill(invalid)
    await click('开启报到密码')
    await css('.settings [role=alert]').filter({ hasText: '报到密码' }).waitFor()
  }
  await registrationField.fill(randomBytes(16).toString('hex'))
  await click('开启报到密码')
  await btn('修改报到密码').waitFor()
  assert.equal(await registrationSwitch.getAttribute('aria-checked'), 'true')
  await click('修改报到密码')
  assert.ok(!(await registrationField.inputValue()))
  await registrationField.fill(randomBytes(16).toString('hex'))
  await page.getByLabel('默认网段池').fill('10.128.0.0/16')
  await click('保存设置')
  await css('.toast').filter({ hasText: '默认设置已保存' }).waitFor()
  assert.equal(await registrationSwitch.getAttribute('aria-checked'), 'true')
  await click('更新报到密码')
  await css('.toast').filter({ hasText: '报到密码已更新' }).waitFor()
  await registrationSwitch.click()
  await click('取消', css('.settings'))
  assert.equal(await registrationSwitch.getAttribute('aria-checked'), 'true')
  await registrationSwitch.click()
  await click('确认关闭')
  await css('.toast').filter({ hasText: '报到密码已关闭' }).waitFor()
  assert.equal(await registrationSwitch.getAttribute('aria-checked'), 'false')
  pass('optional registration password, UTF-8 limits, rotation & confirmed disable')
  await click('房间管理')
  pass('device notes, admin flag & settings')
  step = 'create'
  const name = '临时联调房'
  await click('创建房间')
  step = 'create fields'
  await picture('create')
  await fill('房间名称', name)
  await click('落日', modal)
  await modal.getByLabel('房间类型').selectOption('isolated')
  await fill('人数上限', '6')
  await modal.getByRole('switch').click()
  await fill('房间密码', 'short')
  await click('创建房间', modal)
  await modal.getByRole('alert').waitFor()
  step = 'create submit'
  await fill('房间密码', randomBytes(8).toString('hex'))
  await click('添加端口')
  await confirm('创建房间')
  await card(name)
    .getByText(/10\.128\./)
    .waitFor()
  await page.reload()
  if (!lab) {
    // File previews are intentionally reset on reload. Recreate a room for the remaining actions.
    await click('创建房间')
    await fill('房间名称', name)
    await modal.getByLabel('房间类型').selectOption('isolated')
    await confirm('创建房间')
  } else {
    await card(name).waitFor()
    assert.match(await card(name).locator('img').getAttribute('src'), /desert/)
    await card(name)
      .getByText(/10\.128\./)
      .waitFor()
  }
  pass('room creation, password, cover, subnet & reload')
  step = 'drag device'
  await card(name).scrollIntoViewIfNeeded()
  await dev(host).dragTo(card(name))
  await card(name).locator('.capacity strong').filter({ hasText: '1' }).waitFor()
  await card(name).getByTitle(host, { exact: true }).waitFor()
  await dev(host).dragTo(card(name))
  await css('.toast').filter({ hasText: '设备已在此房间内' }).waitFor()
  assert.equal(await card(name).locator('.capacity strong').innerText(), '1')
  pass('reject short passwords and duplicate drops')
  step = 'click assignment'
  await click('向' + name + '添加设备')
  await modal.locator('.picker button').filter({ hasText: guest }).click()
  await confirm('确认分配')
  await card(name).locator('.capacity strong').filter({ hasText: '2' }).waitFor()
  await card(name).click()
  const row = (who) => css('.member:not(.headings)').filter({ hasText: who })
  if (lab) for (const id of [host, guest]) await text('运行中', row(id)).waitFor({ timeout: 65000 })
  pass('drag & click assignments, two running members')
  step = 'role change'
  await row(host).getByRole('combobox').selectOption('owner')
  await row(host).locator('option[value=owner]:checked').waitFor({ state: 'attached' })
  await row(host).locator('select:enabled').waitFor()
  await detail.locator('.tabs button').last().click()
  await click('添加规则')
  await modal.getByLabel('协议').selectOption('udp')
  await fill('目标端口', '30000')
  await confirm()
  await text('UDP · 30000').waitFor()
  await css('[title=修改规则]').click()
  await modal.getByLabel('对该连接').selectOption('allow')
  await confirm()
  await text('放行').waitFor()
  await click('编辑房间', detail)
  if (!(await modal.getByRole('switch').isChecked())) await modal.getByRole('switch').click()
  await fill('房间密码', randomBytes(8).toString('hex'))
  await confirm()
  await detail.locator('.tabs button').first().click()
  for (const id of [host, guest]) await text('运行中', row(id)).waitFor({ timeout: 65000 })
  pass('role, rule create/edit, password rotation & resync')
  step = 'code-only join mode'
  const joinMode = modal.getByLabel('加入方式', { exact: true })
  const passwordField = modal.getByLabel('房间密码', { exact: true })
  await click('编辑房间', detail)
  assert.equal(await passwordField.getAttribute('required'), null)
  await joinMode.selectOption({ label: '仅凭房间号' })
  assert.equal(await passwordField.count(), 0)
  await confirm()
  await detail.getByText(/仅凭房间号加入/).waitFor()
  await click('编辑房间', detail)
  assert.equal(await joinMode.locator('option:checked').textContent(), '仅凭房间号')
  await joinMode.selectOption({ label: '房间号和密码' })
  assert.notEqual(await passwordField.getAttribute('required'), null)
  await fill('房间密码', randomBytes(8).toString('hex'))
  await confirm()
  await detail.getByText(/房间号和密码加入/).waitFor()
  await click('编辑房间', detail)
  await modal.getByRole('switch', { name: '允许通过房间号加入' }).click()
  await confirm()
  await detail.getByText(/仅管理员分配/).waitFor()
  for (const id of [host, guest]) await text('运行中', row(id)).waitFor()
  pass('explicit code-only opt-in, password reset, self-join off and current members preserved')
  step = 'remove by drag'
  await row(guest).dragTo(css('.remove-zone'))
  await confirm('确认移出房间')
  await row(guest).waitFor({ state: 'hidden' })
  if (lab) await detail.getByText(/项撤销中/).waitFor({ state: 'hidden', timeout: 45000 })
  await click('暂停房间', detail)
  await confirm('确认暂停房间')
  await text('已暂停', detail).waitFor()
  await click('启用房间', detail)
  await confirm('确认启用房间')
  await text('运行中', row(host)).waitFor({ timeout: 65000 })
  step = 'delete'
  await click('删除房间', detail)
  await confirm('确认删除房间')
  await card(name).waitFor({ state: 'hidden', timeout: 55000 })
  pass('remove, pause/resume & deletion')
  step = 'devices and audit'
  await click('设备管理')
  const spareRow = css('tbody tr').filter({ hasText: lab ? '测试设备' : spare })
  await spareRow.locator('[title=拉黑]').click()
  await confirm('确认拉黑设备')
  await click('已拉黑')
  await spareRow.locator('[title=解除拉黑]').click()
  await confirm('确认解除拉黑')
  await click('操作日志')
  await text('删除房间').first().waitFor()
  await click('管理员菜单')
  await click('退出登录')
  await confirm('确认退出登录')
  await btn(lab ? '登录' : '进入演示').waitFor()
  if (lab) {
    await page.reload()
    await btn('登录').waitFor()
  }
  pass('block, unblock, audit & logout')
  if (!lab) await verifyOfflineInvites()
  assert.deepEqual(failures, [])
}
try {
  await verify()
} catch (e) {
  console.error('FAIL', step, lab ? e.name : e.message.slice(0, 550), [...new Set(failures)])
  const msg = await css('.form-error,.sync-error,.toast')
    .allTextContents()
    .catch(() => [])
  if (msg.length) console.error(msg.map((m) => m.slice(0, 80)))
  process.exitCode = 1
} finally {
  if (child) child.stdin.end('\n')
  await browser.close()
  if (exited) {
    const [code] = await exited
    if (code !== 0) process.exitCode = 1
    else pass('lab cleanup')
  }
  const report = {
    pass: !process.exitCode,
    finished: new Date().toISOString(),
    durationMs: Date.now() - start,
    blockedProtectionRequests: injected,
    checks,
  }
  writeFileSync(
    new URL(lab ? './lab-result.json' : './preview-result.json', import.meta.url),
    JSON.stringify(report, null, 2) + '\n'
  )
}
