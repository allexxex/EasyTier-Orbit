// Exercise the production bundle in an offline disposable browser. All network
// requests and clipboard operations are intercepted and use fixture values.
import { chromium } from 'playwright-core'
import { readFileSync, mkdirSync } from 'node:fs'
import { fileURLToPath } from 'node:url'
import assert from 'node:assert/strict'

const dist = new URL('../../backend/internal/webui/dist/', import.meta.url)
const base = 'https://console.example.test'
const device = 'https://devices.example.test:31443'
const origin = ['10.1.2.3:32010', '10.1.2.3:32011']
const peers = origin.flatMap((p) => ['tcp://' + p, 'udp://' + p])
const once = 'c'.repeat(64)
const chain = 'sample-certificate', key = 'sample-private-key'
const login = 'test-session'
const oldPass = 'local-fixture'
const newPass = '新'.repeat(4)
let passwordRequests = 0
const browser = await chromium.launch({ channel: process.env.UI_BROWSER || 'chrome' })
const context = await browser.newContext({
  offline: true,
  serviceWorkers: 'block',
  reducedMotion: 'reduce',
  locale: 'zh-CN',
  viewport: { width: 1360, height: 944 },
})
const page = await context.newPage()
page.setDefaultTimeout(6000)
const failures = []
const patches = [], issued = []
let uploaded = 0
const settings = {
  quick_setup: true, registration_password_required: true, device_url: '', lab: false,
  peers: [], relay_status: [], relay_maintenance: [], subnet_pool: '10.72.0.0/16',
  relay_update: {enabled:false,channel:'stable',busy:false,nodes:[]},
  config_server: '', relay_transport: 'tcp', ttl_seconds: 86400,
}
const certificate = { bootstrap: true, hosts: ['localhost'], sha256: '1'.repeat(64),
  expires_at: '2030-01-01T10:00:00Z' }
let expired = false
const tokenExpiry = () => new Date(Date.now() + (expired ? -60000 : 600000)).toISOString()
const click = (name, region = page) => region.getByRole('button', { name, exact: true }).click()
const field = (name) => page.getByLabel(name, { exact: true })
async function snap(name) {
  await page.evaluate(() => document.fonts.ready)
  assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth), name)
  if (!process.argv.includes('--shots')) return
  const folder = new URL('../screenshots/', import.meta.url)
  mkdirSync(folder, { recursive: true })
  await page.screenshot({ path: fileURLToPath(new URL(name + '.png', folder)), fullPage: true,
    style: '.toast{display:none}' })
}
await page.addInitScript(() => {
  Object.defineProperty(navigator,'clipboard',{ value: { writeText: async value => { window.copied = value } } })
})
page.on('pageerror', () => failures.push('uncaught error'))
await page.route('**/*', async (route) => {
  const req = route.request(), url = new URL(req.url())
  if (url.origin !== base || url.search || url.hash) {
    failures.push('unexpected origin or parameters')
    return route.abort()
  }
  const path = url.pathname
  if (path === '/' || /^\/assets\/[\w.-]+$/.test(path))
    return route.fulfill({ path: fileURLToPath(new URL(path === '/' ? 'index.html' : path.slice(1), dist)) })
  const api = '/api/admin/'
  if (path.startsWith(api)) {
    const name = path.slice(api.length)
    if (name === 'login') return route.fulfill({ json: { token: login } })
    if (req.headers().authorization !== 'Bearer ' + login) failures.push('missing admin session')
    if (name === 'rooms' || name === 'devices') return route.fulfill({ json: [] })
    if (name === 'password') {
      const patch = req.postDataJSON()
      ++passwordRequests
      if (req.method() !== 'POST' || patch.new_password !== newPass || Object.keys(patch).length !== 2)
        failures.push('unexpected password update')
      if (patch.current_password !== oldPass)
        return route.fulfill({ status: 403, json: { error: 'wrong_current_password' } })
      return route.fulfill({ status: 204 })
    }
    if (name === 'relay-networks') return route.fulfill({ json: { pool_enabled: true, available: 32 } })
    if (name === 'settings') {
      if (req.method() === 'PATCH') {
        const patch = req.postDataJSON()
        patches.push(patch)
        Object.assign(settings, patch)
        settings.config_server = settings.device_url.replace('https://', 'wss://')
        settings.relay_status = origin.filter((p) => settings.peers.includes('tcp://' + p)).map(
          (address) => ({ address, state: 'unknown', maintenance: false, rooms: 0, connections: 0 })
        )
      }
      return route.fulfill({ json: settings })
    }
    if (name === 'tls') {
      if (req.method() === 'POST') {
        const data = req.postDataJSON()
        if (data.key_pem === 'mismatched-' + key)
          return route.fulfill({ status: 400, json: { error: 'invalid_tls_pair', ignored_detail: key } })
        if (data.host !== 'devices.example.test' || data.cert_pem !== chain || data.key_pem !== key)
          failures.push('invalid TLS upload')
        certificate.bootstrap = false
        certificate.hosts = [data.host]
        ++uploaded
      }
      return route.fulfill({ json: certificate })
    }
    if (name === 'relay-profile' || name === 'relay-code') {
      const data = req.postDataJSON()
      issued.push({ name, ...data })
      if (name === 'relay-code') return route.fulfill({
        status: 201, json: { code: once, expires_at: tokenExpiry(), device_url: settings.device_url },
      })
      return route.fulfill({ json: {
        role: 'relay', local_relay: 'relay2', relays: [{ id: 'relay2', endpoint: origin[1] }],
      } })
    }
  }
  failures.push('unexpected request')
  return route.abort()
})
try {
  await page.goto(base)
  await field('管理员密码').fill(oldPass)
  await click('登录')
  await page.getByText('管理端已就绪').waitFor()
  await snap('quick-first-login')
  await click('配置中继')
  await page.getByText('初始自签').waitFor()
  await page.getByText('IP 直连', { exact: true }).waitFor()
  assert.equal(await page.getByTestId('tls-sha256').textContent(), certificate.sha256)
  await click('复制指纹')
  await page.getByText('证书指纹已复制').waitFor()
  assert.equal(await page.evaluate(() => window.copied), certificate.sha256)
  await snap('quick-start')
  await field('设备接入地址').fill(base)
  await page.getByText(/请填写独立的 HTTPS/).waitFor()
  assert.equal(await page.getByRole('button', { name: '保存设置' }).isDisabled(), true)
  await field('设备接入地址').fill(device + '/')
  await click('保存设置')
  await page.getByText('wss://devices.example.test:31443').waitFor()
  assert.deepEqual(patches, [{ device_url: device }])
  await click('上传证书')
  assert.equal(await field('设备域名或 IP').inputValue(), 'devices.example.test')
  const upload = async (name, text) => field(name).setInputFiles({
    name: 'test.pem', mimeType: 'application/x-pem-file', buffer: Buffer.from(text),
  })
  await upload('完整证书链', chain)
  await upload('未加密私钥', 'x'.repeat(48 * 1024 + 1))
  await click('校验并应用')
  await page.getByText(/请选择两个非空/).waitFor()
  assert.equal(uploaded, 0)
  assert.equal(await field('未加密私钥').inputValue(), '')
  await upload('完整证书链', chain)
  await upload('未加密私钥', 'mismatched-' + key)
  await click('校验并应用')
  await page.getByText(/证书与私钥不匹配/).waitFor()
  assert.equal(await field('完整证书链').inputValue(), '')
  assert.equal(await field('未加密私钥').inputValue(), '')
  assert.equal((await page.locator('body').textContent()).includes(key), false)
  assert.equal(uploaded, 0)
  await upload('完整证书链', chain)
  await upload('未加密私钥', key)
  await click('校验并应用')
  await page.getByText('已配置', { exact: true }).waitFor()
  assert.equal(uploaded, 1)
  for (const [i, address] of origin.entries()) {
    await click('新增节点')
    await field('中继地址 ' + (i + 1)).fill(address)
  }
  await click('保存设置')
  const rows = page.getByTestId('relay-row')
  await rows.nth(1).waitFor()
  assert.deepEqual(patches[1], { peers })
  assert.equal(await field('中继地址 2').inputValue(), origin[1])
  await click('部署中继', rows.nth(1))
  assert.equal(await page.getByTestId('relay-managed').isChecked(),true)
  await field('内部端口').fill('21111')
  await click('生成接入码')
  await page.getByText(/请避开 21111/).waitFor()
  assert.equal(issued.length, 0)
  await field('内部端口').fill('22010')
  await snap('quick-deploy')
  const file = page.waitForEvent('download')
  await click('下载配置')
  const download = await file
  assert.equal(download.suggestedFilename(), 'relay-relay2.json')
  assert.equal(JSON.parse(readFileSync(await download.path())).relays[0].endpoint, origin[1])
  await download.delete()
  await click('生成接入码')
  await field('一次性接入码').waitFor()
  assert.equal(await field('一次性接入码').inputValue(), once)
  assert.deepEqual(issued, ['relay-profile','relay-code'].map((name) =>
    ({ name, endpoint: origin[1], listen_port: 22010, managed:true })))
  await click('复制接入码')
  assert.equal(await page.evaluate(() => window.copied), once)
  assert.ok(await page.evaluate(([once, key]) => {
    const saved = JSON.stringify([window.sessionStorage, window.localStorage])
    return !saved.includes(once) && !saved.includes(key)
  }, [once, key]))
  await click('隐藏')
  assert.equal(await field('一次性接入码').count(), 0)
  await page.getByTestId('relay-managed').uncheck()
  await page.setViewportSize({ width: 360, height: 800 })
  await snap('quick-phone')
  expired = true
  await click('生成接入码')
  await page.getByText(/接入码已过期/).waitFor()
  assert.deepEqual(issued.at(-1),{name:'relay-code',endpoint:origin[1],listen_port:22010})
  assert.equal(await field('一次性接入码').count(), 0)
  expired = false
  await click('生成接入码')
  await field('一次性接入码').waitFor()
  await page.setViewportSize({ width: 320, height: 720 })
  assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth))
  await field('设备接入地址').fill('')
  assert.equal(await field('一次性接入码').count(), 0)
  await click('保存设置')
  await page.getByText('下发跟随设备报到地址').waitFor()
  assert.deepEqual(patches[2], { device_url: '' })
  await click('房间管理')
  await page.getByText('创建第一个房间，开始分配设备', { exact: false }).waitFor()
  await click('全局设置')
  await click('修改管理员密码')
  const changePassword = async (current, replacement, confirmation = replacement) => {
    await field('当前管理员密码').fill(current)
    await field('新管理员密码').fill(replacement)
    await field('确认新密码').fill(confirmation)
    await click('保存并重新登录')
  }
  for (const rejected of ['short', '新'.repeat(25), ' '.repeat(15), oldPass]) {
    await changePassword(oldPass, rejected)
    await page.getByText(/新密码应为 12/).waitFor()
  }
  await changePassword(oldPass, newPass, 'mismatch')
  await page.getByText(/两次输入的新密码不一致/).waitFor()
  assert.equal(passwordRequests, 0)
  await changePassword('incorrect', newPass)
  await page.getByText(/当前管理员密码不正确/).waitFor()
  for (const label of ['当前管理员密码', '新管理员密码', '确认新密码'])
    assert.equal(await field(label).inputValue(), '')
  assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth))
  await changePassword(oldPass, newPass)
  await field('管理员密码').waitFor()
  assert.equal(passwordRequests, 2)
  assert.equal(await field('管理员密码').inputValue(), '')
  assert.ok(await page.evaluate((secrets) => {
    const stored = JSON.stringify([sessionStorage, localStorage])
    return secrets.every((item) => !stored.includes(item))
  }, [oldPass, newPass, once, key, login]))
  assert.deepEqual(failures, [])
  console.log('PASS web setup, automatic device origin, TLS, same-IP relay profiles, one-use codes, admin password and mobile')
} finally {
  await context.close()
  await browser.close()
}
