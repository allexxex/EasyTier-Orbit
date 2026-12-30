// Run with node tests/relay-settings.mjs. Render the real Vue component in memory.
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import ts from 'typescript'
import * as vue from 'vue'
import { parse, compileScript } from 'vue/compiler-sfc'

const read = (name) => readFileSync(new URL('../src/' + name, import.meta.url), 'utf8')
const imports = {
  vue,
  './HubUpdatePanel.vue': { default: 'hub-update-panel' },
  '@lucide/vue': Object.fromEntries(
    ['KeyRound', 'Network', 'Plus', 'RadioTower', 'Trash2', 'X'].map((k) => [k, 'i']),
  ),
}
function compile(source) {
  const options = { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022 }
  const js = ts.transpileModule(source, { compilerOptions: options }).outputText
  const exports = {}
  Function('require', 'exports', js)((name) => imports[name], exports)
  return exports
}
imports['./types'] = compile(read('admin/types.ts'))
const { errors } = imports['./types']
const { descriptor } = parse(read('admin/ServerSettings.vue'))
const component = compile(
  compileScript(descriptor, { id: 'test', inlineTemplate: true }).content,
).default
const { consoleCall } = compile(read('sample.ts'))

// Only the host operations used by this settings form are needed.
const element = (tag) => ({
  tag,
  props: {},
  children: [],
  addEventListener() {},
  showModal() {
    this.open = true
  },
  close() {
    this.open = false
  },
})
const renderer = vue.createRenderer({
  createElement: element,
  createComment: () => element('comment'),
  createText: (text) => ({ ...element('text'), text }),
  setText: (el, text) => (el.text = text),
  setElementText: (el, text) => (el.text = text),
  parentNode: (el) => el.parent,
  nextSibling: (el) => el.parent.children[el.parent.children.indexOf(el) + 1],
  patchProp: (el, key, _, value) => (el.props[key] = value),
  insert(el, parent, anchor) {
    el.parent = parent
    parent.children.splice(anchor ? parent.children.indexOf(anchor) : parent.children.length, 0, el)
  },
  remove(el) {
    if (el.parent) el.parent.children.splice(el.parent.children.indexOf(el), 1)
  },
})
const base = 'https://admin.example.test'
const api = (method, body) => consoleCall(base, 'settings', method, body)
assert.equal(consoleCall(base, 'login', 'POST', { password: 'orbit-demo' }).status, 200)
const initial = api('GET').data
const originalRooms = consoleCall(base, 'rooms', 'GET').data
const calls = []
const props = vue.reactive({
  settings: { ...initial, relay_transport: undefined },
  owner: true,
  busy: false,
  relay: { pool_enabled: false },
  failure: '',
  async mutate(path, method, body) {
    calls.push([path, method, { ...body }])
    const result = api(method, body)
    props.failure = errors[result.data.error] || ''
    if (result.status === 200) props.settings = api('GET').data
    return result.status === 200
  },
})
const root = element('root')
const app = renderer.createApp({ render: () => vue.h(component, props) })
app.mount(root)
const all = (el) => [el, ...el.children.flatMap(all)]
const find = (test) => all(root).find(test)
const id = (key) => find((el) => el.props['data-testid'] === 'settings-' + key)
const toggle = () => id('relay-transport')
const dialog = () => find((el) => el.tag === 'dialog')
const submit = async (key) => {
  await id(key).parent.parent.props.onSubmit({ preventDefault() {} })
  await vue.nextTick()
}
assert.equal(toggle(), undefined)
assert.equal(
  find((el) => el.props.id === 'relay-transport-help'),
  undefined,
)
props.settings = initial
await vue.nextTick()
assert.equal(toggle().props['aria-checked'], false)
toggle().props.onClick()
await vue.nextTick()
assert.equal(toggle().props['aria-checked'], true)
assert.equal(id('save').props.disabled, false)
assert.equal(calls.length, 0)
find((el) => el.text === '撤销更改').props.onClick()
await vue.nextTick()
assert.equal(id('save').props.disabled, true)
toggle().props.onClick()
await vue.nextTick()
await submit('save')
assert.equal(dialog().open, true)
assert.equal(calls.length, 0)
assert.ok(find((el) => el.text === '仅用 TCP'))
await submit('confirm')
assert.equal(dialog().open, false)
assert.deepEqual(calls, [['settings', 'PATCH', { relay_transport: 'tcp' }]])
assert.deepEqual(api('GET').data.peers, initial.peers)
assert.deepEqual(consoleCall(base, 'rooms', 'GET').data, originalRooms)
assert.equal(id('save').props.disabled, true)
toggle().props.onClick()
await vue.nextTick()
await submit('save')
await submit('confirm')
assert.deepEqual(calls[1], ['settings', 'PATCH', { relay_transport: 'dual' }])

toggle().props.onClick()
await vue.nextTick()
await submit('save')
props.settings = { ...initial, subnet_pool: '10.94.0.0/16' }
await vue.nextTick()
assert.equal(id('confirm').props.disabled, true)
await submit('confirm')
assert.equal(calls.length, 2)
app.unmount()

// Both clients open the same snapshot. A conflicting save must not silently
// put another administrator's relay back into service.
props.settings = api('GET').data
const guarded = renderer.createApp({ render: () => vue.h(component, props) })
guarded.mount(root)
const hold = () => find((el) => el.props['data-testid'] === 'relay-maintenance')
const revision = props.settings.relay_maintenance_revision
assert.ok(revision)
hold().props.onClick()
await vue.nextTick()
const held = [props.settings.relay_status[1].address]
assert.equal(api('PATCH', { relay_maintenance: held, relay_maintenance_revision: revision }).status, 200)
await submit('confirm')
assert.equal(calls.at(-1)[2].relay_maintenance_revision, revision)
assert.ok(all(dialog()).some((el) => el.text === errors.relay_maintenance_conflict))
assert.deepEqual(api('GET').data.relay_maintenance, held)
props.settings = api('GET').data
await vue.nextTick()
assert.ok(id('confirm').props.disabled)
dialog().close()
assert.equal(api('PATCH', { relay_maintenance: [] }).status, 200)
props.settings = { ...api('GET').data, relay_maintenance_revision: undefined }
await vue.nextTick()
hold().props.onClick()
await vue.nextTick()
await submit('confirm')
assert.deepEqual(calls.at(-1)[2], { relay_maintenance: [initial.relay_status[0].address] })
props.settings = { ...initial, relay_status: undefined, relay_maintenance: undefined }
await vue.nextTick()
assert.equal(hold(), undefined)
guarded.unmount()
assert.equal(api('PATCH', { relay_maintenance: [] }).status, 200)
console.log('PASS stale relay edits, refresh, and old maintenance API compatibility')

assert.equal(api('PATCH', { relay_transport: 'invalid' }).data.error, 'invalid_relay_transport')
assert.ok(errors.invalid_relay_transport)
const mismatch = ['tcp://a.test:11010', 'udp://a.test:11011']
assert.equal(api('PATCH', { relay_transport: 'tcp', peers: mismatch }).data.error, 'relay_requires_tcp')
assert.ok(errors.relay_requires_tcp.includes('TCP'))
assert.equal(api('PATCH', { peers: mismatch }).status, 200)
props.settings = api('GET').data
const invalid = renderer.createApp({ render: () => vue.h(component, props) })
invalid.mount(root)
toggle().props.onClick()
await vue.nextTick()
await submit('save')
await submit('confirm')
assert.equal(dialog().open, true)
assert.ok(all(dialog()).some((el) => el.text === errors.relay_requires_tcp))
assert.equal(toggle().props['aria-checked'], true)
assert.equal(api('GET').data.relay_transport, 'dual')
assert.deepEqual(api('GET').data.peers, mismatch)
invalid.unmount()
assert.equal(
  api('PATCH', { relay_transport: 'tcp', peers: [...mismatch, 'tcp://a.test:11011'] }).status,
  200,
)
console.log(
  'PASS legacy settings, draft, undo, confirmation, isolated PATCH, conflict, transport errors',
)
