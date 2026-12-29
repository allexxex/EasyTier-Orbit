// Sign previously verified upstream release metadata; never distribute a private key.
import { createPrivateKey, createPublicKey, sign } from 'node:crypto'
import { readFileSync, writeFileSync } from 'node:fs'
const [privateKeyPath, manifestPath, output] = process.argv.slice(2)
if (!privateKeyPath || !manifestPath || !output) throw Error('Usage: node core-feed.mjs PRIVATE_PEM VERIFIED_MANIFEST.json latest.json')
const key = createPrivateKey(readFileSync(privateKeyPath))
if (key.asymmetricKeyType !== 'ed25519') throw Error('Use Ed25519')
const releases = JSON.parse(readFileSync(manifestPath, 'utf8'))
if (!Array.isArray(releases) || releases.length > 32) throw Error('Invalid release list')
const versions = new Set()
for (const r of releases) {
  if (!/^2\.7\.[0-9]{1,8}$/.test(r.version) || Number(r.version.split('.')[2]) < 3 ||
      versions.has(r.version) || !/^[0-9a-f]{64}$/.test(r.digest) ||
      !Number.isSafeInteger(r.size) || r.size < 1 || r.size > 96 * 1024 * 1024) throw Error('Invalid release metadata')
  versions.add(r.version)
}
const payload = JSON.stringify({product:'easytier-orbit-core-windows-x64', expires: Math.floor(Date.now()/1000)+7*86400, releases: releases.map(({version,digest,size}) => ({version,digest,size}))})
const signature = sign(null, Buffer.from(payload), key).toString('hex')
writeFileSync(output, JSON.stringify({payload,signature})+'\n', {flag:'wx'})
const pub = createPublicKey(key).export({format:'jwk'})
console.log('ORBIT_CORE_KEY='+Buffer.from(pub.x,'base64url').toString('hex'))
