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
    await invoke('finish', { passed: true })
  } catch {
    await invoke('finish', { passed: false })
  }
})()
