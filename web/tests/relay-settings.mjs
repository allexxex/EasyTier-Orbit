// Exercise the actual settings template and draft logic in memory, with no HTTP or browser.
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { compileFunction } from 'node:vm'
import ts from 'typescript'
import * as Vue from 'vue'
import { parse, compileScript } from 'vue/compiler-sfc'

const read = (name) => readFileSync(new URL('../src/' + name, import.meta.url), 'utf8')
const modules = {
  vue: { ...Vue, withDirectives: (node) => node }, // No DOM input bindings in this renderer.
  '@lucide/vue': new Proxy({}, { get: () => 'svg' }),
  './CertificatePanel.vue': { default: 'certificate' },
  './AdminPassword.vue': { default: 'admin-password' },
  './HubUpdatePanel.vue': { default: 'hub-update-panel' },
  './RelayInstaller.vue': { default: 'installer' },
  './RelayUpdatePanel.vue': { default: 'relay-update-panel' },
}
function compile(source) {
  const { outputText } = ts.transpileModule(source, {
    compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022 },
  })
  const exports = {}
  compileFunction(outputText, ['require', 'exports'])((name) => {
    if (name.endsWith('.webp')) return { default: name }
    assert.ok(Object.hasOwn(modules, name), name)
    return modules[name]
  }, exports)
  return exports
}
const model = (modules['./model'] = compile(read('model.ts')))
const { example } = compile(read('sample.ts'))
const settings = () => example('settings', 'GET')
const ui = Vue.reactive({ page: 'settings', settings: settings(), error: '', busy: false })
const changes = []
modules['./store'] = {
  ui,
  pool: Vue.ref([]),
  save(path, method, data, _message, reset) {
    assert.equal(path, 'settings')
    assert.equal(method, 'PATCH')
    changes.push(data)
    example(path, method, data)
    ui.settings = settings()
    reset()
  },
}
const { descriptor } = parse(read('Manage.vue'), { filename: 'Manage.vue' })
const component = compile(
  compileScript(descriptor, { id: 'settings', inlineTemplate: true }).content
).default
const scope = Vue.effectScope()
const render = scope.run(() => component.setup({}))
const nodes = (v) => [v, ...(Array.isArray(v.children) ? v.children.flatMap(nodes) : [])]
const find = (match) => nodes(render({}, [])).find(match)
const toggle = () => find((v) => v.props?.id === 'relay-tcp')?.props
const save = () => find((v) => v.props?.class === 'btn primary').props
const submit = () => find((v) => v.type === 'form').props.onSubmit({ preventDefault() {} })
const reload = () => find((v) => v.type === 'button' && v.children?.trim?.() === '重新载入').props.onClick()

const before = settings()
assert.equal(toggle().role, 'switch')
assert.equal(toggle().type, 'button')
assert.equal(toggle()['aria-checked'], false)
assert.ok(save().disabled)
toggle().onClick()
assert.equal(toggle()['aria-checked'], true)
assert.equal(ui.settings.relay_transport, 'dual')
assert.equal(changes.length, 0)
assert.ok(!save().disabled)
ui.settings = settings()
await Vue.nextTick()
assert.equal(toggle()['aria-checked'], true)
reload()
assert.ok(save().disabled)
assert.equal(toggle()['aria-checked'], false)
toggle().onClick()
submit()
assert.deepEqual(changes, [{ relay_transport: 'tcp' }])
assert.notEqual(settings().relay_maintenance_revision, before.relay_maintenance_revision)
assert.deepEqual(settings(), {
  ...before,
  relay_transport: 'tcp',
  relay_maintenance_revision: settings().relay_maintenance_revision,
})
assert.ok(save().disabled)
toggle().onClick()
submit()
assert.deepEqual(changes[1], { relay_transport: 'dual' })
assert.deepEqual(settings(), before)

// Concurrent changes and older servers cannot cause a hidden preference to be submitted.
toggle().onClick()
ui.settings = { ...before, relay_transport: 'tcp' }
await Vue.nextTick()
submit()
assert.match(ui.error, /重新载入/)
assert.equal(changes.length, 2)
reload()
ui.busy = true
assert.ok(toggle().disabled)
ui.busy = false
for (const mode of ['unknown', undefined]) {
  const old = { ...before }
  if (mode === undefined) delete old.relay_transport
  else old.relay_transport = mode
  ui.settings = old
  await Vue.nextTick()
  assert.equal(toggle(), undefined)
  assert.equal(
    find((v) => v.props?.id === 'relay-tcp-hint'),
    undefined
  )
}
find((v) => v.props?.placeholder === '10.84.0.0/16').props['onUpdate:modelValue']('10.128.0.0/16')
submit()
assert.deepEqual(changes[2], { subnet_pool: '10.128.0.0/16' })
const maintenance = () => find((v) => v.props?.['data-testid'] === 'relay-maintenance')?.props
const confirmHold = () => find((v) => v.children?.trim?.() === '确认进入维护')?.props
ui.settings = settings()
await Vue.nextTick()
maintenance().onClick()
assert.equal(confirmHold().disabled, false)
ui.settings = { ...settings(), relay_maintenance: [before.relay_status[1].address] }
await Vue.nextTick()
assert.equal(confirmHold().disabled, true)
confirmHold().onClick()
assert.equal(changes.length, 3)
ui.settings = { ...settings(), relay_maintenance: undefined, relay_status: undefined }
await Vue.nextTick()
assert.equal(maintenance(), undefined)
// The cached UI cannot see an overlapping administrator's change until PATCH.
ui.settings = settings()
await Vue.nextTick()
const revision = ui.settings.relay_maintenance_revision
assert.ok(revision)
maintenance().onClick()
const held = [ui.settings.relay_status[1].address]
example('settings', 'PATCH', { relay_maintenance: held, relay_maintenance_revision: revision })
assert.throws(() => confirmHold().onClick(), { message: model.errors.relay_maintenance_conflict })
assert.equal(changes.at(-1).relay_maintenance_revision, revision)
assert.deepEqual(settings().relay_maintenance, held)
ui.settings = settings()
await Vue.nextTick()
assert.ok(confirmHold().disabled)
// A legacy maintenance endpoint does not accept extra request properties.
ui.settings = { ...settings(), relay_status: undefined }
await Vue.nextTick()
example('settings', 'PATCH', { relay_maintenance: [] })
ui.settings = { ...settings(), relay_maintenance_revision: undefined }
await Vue.nextTick()
maintenance().onClick()
confirmHold().onClick()
assert.deepEqual(changes.at(-1), { relay_maintenance: [before.relay_status[0].address] })
example('settings', 'PATCH', { relay_maintenance: [] })
scope.stop()

const current = settings()
for (const [data, code] of [
  [{ relay_transport: 'unknown' }, 'invalid_relay_transport'],
  [{ relay_transport: 'tcp', peers: ['udp://lab.test:3', 'tcp://lab.test:4'] }, 'relay_requires_tcp'],
  [{ relay_transport: 'tcp', peers: ['udp://one.test:3', 'tcp://two.test:3'] }, 'relay_requires_tcp'],
  [{ relay_maintenance: current.relay_status.map((r) => r.address) }, 'relay_maintenance_exhausted'],
  [{ relay_maintenance: ['missing.test:11010'] }, 'invalid_relay_maintenance'],
  [
    { relay_maintenance: [current.relay_status[0].address, current.relay_status[0].address] },
    'invalid_relay_maintenance',
  ],
]) {
  assert.ok(model.errors[code])
  assert.throws(() => example('settings', 'PATCH', data), { message: model.errors[code] })
  assert.deepEqual(settings(), current)
}
const patch = (data) => example('settings', 'PATCH', data)
const host = '[2001:db8::1]'
const peers = ['tcp://' + host + ':4', 'udp://' + host + ':4', 'tcp://' + host + ':5']
patch({ peers, relay_maintenance: [host + ':4'] })
assert.deepEqual(
  settings().relay_status.map((r) => [r.address, r.maintenance]),
  [
    [host + ':4', true],
    [host + ':5', false],
  ]
)
assert.throws(() => patch({ peers: peers.slice(0, 2) }), {
  message: model.errors.relay_maintenance_exhausted,
})
example('rooms', 'POST', { name: '维护测试', type: 'game' })
assert.deepEqual(
  settings().relay_status.map((r) => r.rooms),
  [0, 1]
)
patch({ relay_maintenance: [] })
assert.deepEqual(
  settings().relay_status.map((r) => r.rooms),
  [0, 1]
)
console.log('PASS relay maintenance conflicts, legacy servers, IPv6 grouping and new-room scope')
console.log('PASS relay draft, reset, minimal PATCH, concurrent updates, legacy servers, TCP pairs')
