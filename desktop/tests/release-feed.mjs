// Offline only. The deterministic test vector is shared with update.rs.
// No private key file, network traffic, installer execution or release output.
import assert from 'node:assert/strict'
import { createPrivateKey, createPublicKey, verify } from 'node:crypto'
import { mkdtempSync, readFileSync, realpathSync, rmSync, writeFileSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { fileURLToPath } from 'node:url'
import { envelope, inspect, writeFeed } from '../scripts/release-feed.mjs'

const key = createPrivateKey({
  format: 'der', type: 'pkcs8',
  key: Buffer.concat([Buffer.from('302e020100300506032b657004220420', 'hex'), Buffer.alloc(32, 42)]),
})
const pub = createPublicKey(key)
const pinned = Buffer.from(pub.export({ format:'jwk' }).x, 'base64url').toString('hex')
const pem = key.export({ type:'pkcs8', format:'pem' })
const meta = { version: '0.8.1', bytes: 4532, sha256: 'af'.repeat(32) }
const raw = envelope(meta, pem, pinned, 14, 123456)
const outer = JSON.parse(raw)
assert.deepEqual(Object.keys(outer), ['release','signature'])
assert.deepEqual(JSON.parse(outer.release), {
  product: 'easytier-orbit-windows-x64', ...meta, expires: 123456+86400*14,
})
assert.equal(outer.signature.length,128)
const valid = (text) => verify(null, Buffer.from(text), pub, Buffer.from(outer.signature, 'hex'))
assert.equal(valid(outer.release), true)
assert.equal(valid(outer.release.replace('0.8.1','0.8.2')), false)
assert.equal(raw.includes(pinned), false)
for (const version of ['0.8.1-beta','1.2','1.00.0','65536.0.1','0.8.1+a']) {
  assert.throws(() => envelope({...meta,version},pem,pinned,1), /version/)
}
for (const days of [0,1.5,32]) assert.throws(() => envelope(meta,pem,pinned,days), /days/)
for (const bytes of [-1,0,1.1,768*1024*1024+1])
  assert.throws(() => envelope({...meta,bytes},pem,pinned,1), /metadata/)
assert.throws(() => envelope(meta,pem,'00'.repeat(32),1), /key_mismatch/)
assert.throws(() => envelope({...meta,sha256:'not-a-digest'},pem,pinned,1), /metadata/)
// Windows runners may expose TEMP with short names or different casing.
// Give the fixture a canonical path so inspect() reaches the digest check.
const work = mkdtempSync(join(realpathSync.native(tmpdir()),'orbit-feed-test-'))
try {
  writeFeed(work,raw)
  assert.throws(() => writeFeed(work,'other'),{code:'EEXIST'})
  assert.equal(readFileSync(join(work,'latest.json'),'utf8'),raw)
  const target = join(work,'EasyTier-Orbit-0.8.1-Setup-x64.exe')
  writeFileSync(target,'inert test fixture')
  writeFileSync(target+'.sha256','00'.repeat(32)+'  EasyTier-Orbit-0.8.1-Setup-x64.exe\n')
  await assert.rejects(inspect(target,'0.8.1'),/sha256/)
} finally {
  rmSync(work,{recursive:true,force:true})
}
console.log('PASS signed manifest, tamper rejection, key pinning, bounds, exclusive output')
if (process.argv.includes('--artifacts')) {
  const base = new URL('../release/0.8.0/local-only/',import.meta.url)
  const full = fileURLToPath(new URL('EasyTier-Orbit-0.8.0-Setup-x64.exe',base))
  const lite = fileURLToPath(new URL('EasyTier-Orbit-0.8.0-Lite-Setup-x64.exe',base))
  const release = await inspect(full,'0.8.0')
  assert.equal(release.sha256,readFileSync(full+'.sha256','utf8').split(' ')[0])
  await assert.rejects(inspect(lite,'0.8.0'),/filename/)
  await assert.rejects(inspect(full,'0.8.1'),/filename/)
  console.log('PASS full setup metadata, layout and hash. Lite and wrong version rejected')
}
