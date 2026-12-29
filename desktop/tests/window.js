// Injected only by the hidden, isolated WebView test.
;(async () => {
  if (window.top !== window.self) return
  const wait = async (fn) => {
    for (let i = 0; i < 120; i++) {
      const value = fn()
      if (value) return value
      await new Promise((done) => setTimeout(done, 70))
    }
    throw Error('timeout')
  }
  const get = (name) => document.querySelector('[data-testid="' + name + '"]')
  const invoke = await wait(() => window.__TAURI_INTERNALS__?.invoke)
  const report = (stage) => invoke('checkpoint', { stage })
  function enter(input, text) {
    input.value = text
    input.dispatchEvent(new Event('input', { bubbles: true }))
  }
  try {
    const picks = () => document.querySelectorAll('[data-testid="pick-server"]')
    const both = () => document.querySelectorAll('aside.rail .symbol .dot.ok').length === 2
    if (sessionStorage.getItem('orbit-test-reload')) {
      sessionStorage.removeItem('orbit-test-reload')
      await wait(() => get('join-open') && both() && picks().length === 2)
      if (get('admin-ready') || !get('admin-tab')) throw Error('admin after reload')
      await report('profile_reload')
      get('settings').click()
      const off = await wait(() => get('disconnect'))
      off.click()
      await wait(() => get('address'))
      if (get('join-open') || get('address').value !== 'ORBIT_LAB_SECOND_GATEWAY')
        throw Error('disconnect')
      await report('disconnected')
      picks()[0].click()
      await wait(() => get('room')?.textContent.includes('Orbit Window Lab'))
      if (both() || !get('admin-tab')) throw Error('other server')
      await report('other_connection_preserved')
      await report('pass')
      return
    }
    await report('injected')
    const address = await wait(() => get('address'))
    if (address.value || get('join-open') || document.querySelector('.demo-tag')) throw Error('initial')
    await report('landing')
    enter(address, 'ORBIT_LAB_GATEWAY')
    await Promise.resolve()
    get('connect').click()
    await wait(() => get('join-open'))
    if (get('admin-tab')) throw Error('unconfigured')
    await report('device_pending')
    get('settings').click()
    const admin = await wait(() => get('admin'))
    await report('settings')
    admin.click()
    const url = await wait(() => get('admin-address'))
    enter(url, 'ORBIT_LAB_CONSOLE')
    await Promise.resolve()
    get('admin-save').click()
    const password = await wait(() => get('admin-password'))
    await report('admin_configured')
    enter(password, 'ORBIT_LAB_LOGIN')
    await Promise.resolve()
    get('admin-login').click()
    await wait(() => get('admin-ready'))
    if (document.querySelector('iframe') || sessionStorage.getItem('et.rooms.admin'))
      throw Error('session')
    if (
      [JSON.stringify(localStorage), JSON.stringify(sessionStorage)].some((s) =>
        s.includes('ORBIT_LAB_LOGIN'),
      )
    )
      throw Error('saved password')
    await report('console_login')
    get('room-create').click()
    enter(await wait(() => get('room-name')), 'Orbit Window Lab')
    await Promise.resolve()
    get('room-save').click()
    const lab = await wait(() =>
      [...document.querySelectorAll('[data-testid="room-members"]')].find((button) =>
        button.textContent.includes('Orbit Window Lab'),
      ),
    )
    await report('native_room_created')
    lab.click()
    const options = await wait(() => get('room-add-device'))
    const snapshot = await invoke('device', {
      base: 'ORBIT_LAB_GATEWAY',
      action: 'refresh',
      payload: {},
    })
    options.value = snapshot.device_id
    options.dispatchEvent(new Event('change', { bubbles: true }))
    await wait(() => !get('room-add').disabled)
    get('room-add').click()
    await wait(() => get('room-role'))
    await report('native_room_assignment')
    get('admin-devices').click()
    await wait(() => get('device-row'))
    await report('native_admin_devices')
    get('admin-settings').click()
    await wait(() => get('settings-config')?.textContent.includes('127.0.0.1'))
    get('admin-audit').click()
    await wait(() => get('audit-entry'))
    await report('native_settings_and_audit')
    get('admin-lock').click()
    await wait(() => get('room') && get('admin-tab') && !get('admin-ready'))
    await report('admin_locked')
    get('add-server').click()
    enter(await wait(() => get('server-name')), 'Second test server')
    enter(get('server-address'), 'ORBIT_LAB_SECOND_GATEWAY')
    enter(get('admin-address'), 'ORBIT_LAB_SECOND_CONSOLE')
    await Promise.resolve()
    get('server-save').click()
    await wait(() => both() && picks().length === 2 && !get('room') && get('join-open'))
    await report('second_connected')
    sessionStorage.setItem('orbit-test-reload', '1')
    location.reload()
  } catch {
    await report('error')
  }
})()
