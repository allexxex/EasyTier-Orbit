import { mkdir } from 'node:fs/promises'
import { fileURLToPath } from 'node:url'
import { chromium } from 'playwright-core'

const entry = new URL('../preview/index.html', import.meta.url)
const shots = new URL('../screenshots/', import.meta.url)
const desktop = { width: 1010, height: 696 }
const compact = { width: 810, height: 568 }
const server = 'https://protected.example.test'
const demoPassword = 'orbit-demo'
let stage = 'launch'
let browser

function check(value) {
  if (!value) throw new Error(stage)
}

async function run() {
  await mkdir(shots, { recursive: true })
  browser = await chromium.launch({ channel: 'chrome', headless: true })
  const context = await browser.newContext({
    viewport: desktop,
    deviceScaleFactor: 1,
    locale: 'zh-CN',
    reducedMotion: 'reduce',
    offline: true,
    serviceWorkers: 'block',
  })
  let unexpectedTraffic = false
  let scriptError = false
  await context.route('**/*', (route) => {
    const url = new URL(route.request().url())
    url.hash = ''
    if (url.href === entry.href || url.protocol === 'data:' || url.protocol === 'blob:') {
      return route.continue()
    }
    unexpectedTraffic = true
    return route.abort()
  })
  await context.routeWebSocket(/.*/, (socket) => {
    unexpectedTraffic = true
    return socket.close()
  })
  const page = await context.newPage()
  page.setDefaultTimeout(8000)
  page.on('pageerror', () => {
    scriptError = true
  })
  const id = (name) => page.getByTestId(name)
  const rooms = id('room')
  const switches = rooms.getByRole('switch')
  const registration = id('registration')
  const address = id('address')
  const connect = id('connect')
  const join = id('join-open')
  const passed = () => {
    check(!scriptError && !unexpectedTraffic)
    console.log('[Orbit] PASS', stage)
  }

  async function noJoin() {
    for (const name of ['join-open', 'code', 'password', 'join-submit']) {
      check((await id(name).count()) === 0)
    }
  }

  async function layout(viewport) {
    await page.setViewportSize(viewport)
    check(
      await page.evaluate(async () => {
        await document.fonts.ready
        await Promise.all(
          [...document.images].filter((img) => img.clientWidth).map((img) => img.decode()),
        )
        await new Promise((done) => requestAnimationFrame(() => requestAnimationFrame(done)))
        const targets = document.querySelectorAll('html,body,#app,[data-testid="room"],[role="dialog"]')
        return (
          document.documentElement.scrollHeight <= innerHeight + 1 &&
          [...targets].every((el) => !el.clientWidth || el.scrollWidth <= el.clientWidth + 1)
        )
      }),
    )
  }

  async function capture(name) {
    await page.mouse.move(1, 1)
    await page.getByRole('status').waitFor({ state: 'hidden' })
    await layout(compact)
    await layout(desktop)
    const secret = page.locator(
      'input[type=password],input[data-testid=registration],input[data-testid=password]',
    )
    check(await secret.evaluateAll((fields) => fields.every((field) => field.value === '')))
    await page.screenshot({
      path: fileURLToPath(new URL(name + '.png', shots)),
      animations: 'disabled',
      caret: 'hide',
    })
  }

  stage = 'first_use'
  await page.goto(entry.href)
  await address.waitFor()
  check((await address.inputValue()) === '')
  check(await connect.isDisabled())
  await noJoin()
  await capture('home')
  passed()

  stage = 'registration_required'
  await address.fill(server)
  await noJoin()
  await connect.click()
  await registration.waitFor()
  check((await registration.inputValue()) === '')
  await noJoin()
  await capture('password')
  passed()

  stage = 'reject_bad_registration'
  await registration.fill('invalid-demo')
  await connect.click()
  await page.getByRole('alert').first().waitFor()
  await noJoin()
  check((await rooms.count()) === 0)
  passed()

  stage = 'pending_device'
  await registration.fill(demoPassword)
  await connect.click()
  await join.waitFor()
  check((await rooms.count()) === 0)
  await capture('pending')
  passed()

  for (let n = 1; n <= 3; n++) {
    stage = 'join_room_' + n
    await join.click()
    await id('code').fill('ORBIT' + n)
    await id('password').fill(demoPassword)
    await id('join-submit').click()
    await id('join-submit').waitFor({ state: 'hidden' })
    await rooms.nth(n - 1).waitFor()
    check((await rooms.count()) === n && (await switches.count()) === n)
    passed()
  }

  stage = 'rooms'
  await capture('rooms')
  passed()

  stage = 'room_members'
  await rooms.first().getByTestId('detail').click()
  await id('members').waitFor()
  await capture('members')
  await page.keyboard.press('Escape')
  await id('members').waitFor({ state: 'hidden' })
  passed()

  stage = 'single_room_switch'
  const active = async () => rooms.getByRole('switch', { checked: true }).count()
  const initial = await active()
  check(initial > 0)
  const enabledRoom = rooms.getByRole('switch', { checked: true }).first()
  await enabledRoom.click()
  await page.waitForFunction((expected) => {
    const all = document.querySelectorAll('[data-testid=room] [role=switch]')
    return (
      [...all].filter((el) => el.getAttribute('aria-checked') === 'true' || el.checked).length ===
      expected
    )
  }, initial - 1)
  check((await active()) === initial - 1 && (await rooms.count()) === 3)
  passed()

  stage = 'settings'
  await id('settings').click()
  await id('settings-page').waitFor()
  await capture('settings')
  passed()

  stage = 'disconnect_and_resume'
  await id('disconnect').click()
  await address.waitFor()
  await noJoin()
  check((await address.inputValue()) === server)
  await connect.click()
  await rooms.nth(2).waitFor()
  check((await rooms.count()) === 3 && !(await registration.isVisible()))
  check((await active()) === initial - 1)
  check(
    await page.evaluate((secret) => {
      const text = JSON.stringify([localStorage, sessionStorage, location.href])
      return !text.includes(secret) && !text.includes('invalid-demo')
    }, demoPassword),
  )
  passed()
}

try {
  await run()
} catch {
  console.error('[Orbit] FAIL', stage)
  process.exitCode = 1
} finally {
  await browser?.close().catch(() => {})
}
