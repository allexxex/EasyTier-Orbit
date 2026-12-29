// Included exclusively in the offline WebView2 test binary.
;(async () => {
  if (window.top !== window.self) return
  const wait = async (fn) => {
    for (let n = 0; n < 100; n++) {
      const value = fn()
      if (value) return value
      await new Promise((resolve) => setTimeout(resolve, 70))
    }
    throw Error('timeout')
  }
  const id = (name) => document.querySelector('[data-testid="' + name + '"]')
  const invoke = await wait(() => window.__TAURI_INTERNALS__?.invoke)
  try {
    if (sessionStorage.getItem('verify-tray')) {
      await wait(() => id('address')?.value === 'https://first.example.test')
      for (let n = 0; n < 30; n++) {
        if (await invoke('pick_from_tray')) break
        await new Promise(resolve => setTimeout(resolve, 80))
      }
      await wait(() => id('address')?.value === 'https://second.example.test')
      const saved = JSON.parse(localStorage.getItem('orbit.servers.v1'))
      if (saved.selected !== 'https://second.example.test' || saved.servers.some(s => s.active))
        throw Error('unexpected tray state')
      await invoke('finish', { passed: true })
      return
    }
    const setup = await wait(() => id('core-setup'))
    if (id('address').value || id('join-open') || id('room')) throw Error('unexpected profile')
    setup.click()
    const pick = await wait(() => id('core-pick') && !id('core-pick').disabled && id('core-pick'))
    pick.click()
    await wait(() => id('core-state')?.textContent === '已就绪')
    id('core-done').click()
    await wait(() => id('connect')?.disabled)
    if (id('join-open') || id('room') || localStorage.getItem('orbit.servers.v1'))
      throw Error('unexpected connection')
    const servers = ['first', 'second'].map(name => ({
      name, device: 'https://' + name + '.example.test', admin: '', active: false,
    }))
    localStorage.setItem('orbit.servers.v1', JSON.stringify({ servers, remember: false }))
    sessionStorage.setItem('verify-tray', '1')
    location.reload()
  } catch {
    await invoke('finish', { passed: false })
  }
})()
