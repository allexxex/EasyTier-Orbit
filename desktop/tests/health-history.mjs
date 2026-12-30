// In-memory snapshots only. Node 24 can load the same TypeScript used by the panel.
import assert from 'node:assert/strict'
import { reactive, ref, nextTick } from 'vue'
import { health, sampleLimit } from '../src/health.ts'

function snapshot(...delays) {
  return {
    status: 'approved',
    rooms: delays.map((latency_ms) => ({
      status: 'running',
      enabled: true,
      room_enabled: true,
      latency_ms,
    })),
  }
}
const a = reactive({ device: 'first', active: true, data: snapshot(20, 35) })
const b = reactive({ device: 'second', active: true, data: snapshot(3) })
const servers = reactive([a, b])
const selected = ref(a)
const diagnostics = health(servers, selected, ref())
const row = (server) => diagnostics.observed.value.find((r) => r.server === server)
assert.deepEqual(row(a).samples, [35])
selected.value = b
servers.reverse()
b.data = snapshot(22)
await nextTick()
assert.deepEqual(row(b).samples, [3, 22])
assert.deepEqual(row(a).samples, [35])
a.data = snapshot(35)
await nextTick()
assert.deepEqual(row(a).samples, [35, 35])
assert.equal(row(a).events.length, 1)
a.fault = 'offline'
await nextTick()
a.data = snapshot(0)
a.fault = null
await nextTick()
assert.deepEqual(row(a).samples, [35, 35, null, 0])
a.active = false
a.data = null
await nextTick()
assert.equal(row(a).samples.at(-1), null)
assert.equal(row(a).state, 'idle')
a.active = true
a.data = snapshot(4, NaN)
await nextTick()
assert.equal(row(a).state, 'relay_unknown')
assert.equal(row(a).samples.at(-1), null)
for (let i = 0; i < sampleLimit + 3; i++) {
  a.data = snapshot(i % 2 ? 180 : 10)
  await nextTick()
}
assert.equal(row(a).samples.length, sampleLimit)
assert.equal(row(a).events.length, 12)
assert.deepEqual(row(b).samples, [3, 22])
const report = JSON.parse(diagnostics.report())
assert.ok(report.servers.every((s) => !('samples' in s) && s.events.every((e) => !('time' in e))))
a.device = 'replacement'
a.data = snapshot(12)
await nextTick()
assert.deepEqual(row(a).samples, [12])
assert.equal(row(a).events.length, 1)
for (const state of ['network_conflict', 'network_unverified']) {
  const data = snapshot(12, 4)
  Object.assign(data.rooms[1], {
    status: state, conflict_reason: 'ip', conflict_adapter: 'private-vpn', virtual_ip: '10.63.3.1',
  })
  a.data = data
  await nextTick()
  assert.equal(row(a).state, state)
  assert.equal(row(a).latency_ms, null)
  assert.doesNotMatch(diagnostics.report(), /private-vpn|conflict_reason|10\.63\.3/)
  a.data.rooms[1].enabled = false
  await nextTick()
  assert.equal(row(a).state, 'connected')
  a.data.rooms[1].legacy_paused = true
  await nextTick()
  assert.equal(row(a).state, state)
}
console.log('[Orbit] PASS network_protection_history_redaction_and_user_disabled_rooms')
console.log('[Orbit] PASS bounded_snapshot_history_gaps_and_server_isolation')
