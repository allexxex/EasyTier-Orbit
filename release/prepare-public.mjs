#!/usr/bin/env node
// Offline packaging only. The release signer and network credentials stay out of this step.
import { createHash, createPublicKey, verify } from 'node:crypto'
import { existsSync, lstatSync, mkdirSync, readFileSync, realpathSync, readdirSync, writeFileSync } from 'node:fs'
import { basename, dirname, isAbsolute, join, relative, resolve, sep } from 'node:path'
import { gunzipSync } from 'node:zlib'

const publicKey = createPublicKey({
  format: 'der',
  type: 'spki',
  key: Buffer.from('302a300506032b6570032100d7a8920e5090bb19bd521d91fc4fdda6aa3c2cef8b0f54edb452abfe83cdad3b', 'hex'),
})
const lock = new URL('./windows-bundle.json', import.meta.url)
const pins = existsSync(lock) ? JSON.parse(readFileSync(lock, 'utf8')) : {
  commit: '2a1d058095a2dc265343efb611beaace529c5f2d',
  source_sha256: '10908a8a5095a19ef47f252a1aed036a252c7632422c4c7a49dbb96882ffaea6',
}
if (!/^[a-f0-9]{40}$/.test(pins.commit) || !/^[a-f0-9]{64}$/.test(pins.source_sha256)) throw Error('Invalid source pins')
const sourceName = 'EasyTier-' + pins.commit.slice(0, 7) + '-source.tar.gz'
const sourceHash = pins.source_sha256
const sha = bytes => createHash('sha256').update(bytes).digest('hex')
const check = (ok, message) => { if (!ok) throw Error(message) }

function read(dir, name, limit = 256 * 1024 ** 2) {
  const path = join(dir, name)
  const info = lstatSync(path)
  check(info.isFile() && info.size > 0 && info.size <= limit, 'Invalid candidate file: ' + name)
  return readFileSync(path)
}

function manifest(bytes) {
  const text = bytes.toString('utf8').trim()
  const envelope = JSON.parse(text)
  const { payload, signature } = envelope
  check(JSON.stringify({ payload, signature }) === text && typeof payload === 'string'
    && typeof signature === 'string' && /^[0-9a-f]{128}$/.test(signature)
    && verify(null, Buffer.from(payload), publicKey, Buffer.from(signature, 'hex')), 'Invalid hub signature')
  const m = JSON.parse(payload)
  check(JSON.stringify(m) === payload && Object.keys(m).length === 8
    && m.product === 'easytier-orbit-hub-linux-amd64' && /^0\.11\.(?:0|[1-9][0-9]{0,2})$/.test(m.version)
    && ['preview', 'stable'].includes(m.channel) && m.db_schema === 3 && m.deployment_format === 2
    && m.archive === 'et-orbit-' + m.version + '-linux-amd64.tar.gz'
    && Number.isSafeInteger(m.bytes) && m.bytes > 0 && m.bytes <= 64 * 1024 ** 2
    && /^[0-9a-f]{64}$/.test(m.sha256), 'Incompatible hub manifest')
  return m
}

function verifyComponent(bytes, m, product, archive, content, limit) {
  const text = bytes.toString('utf8').trim()
  const { payload, signature } = JSON.parse(text)
  const expected = JSON.stringify({ product:'easytier-orbit-'+product, version:m.version,
    channel:m.channel, archive, bytes:content.length, sha256:sha(content) })
  check(content.length > 0 && content.length <= limit * 1024**2 && payload === expected
    && JSON.stringify({ payload, signature }) === text && typeof signature === 'string'
    && /^[0-9a-f]{128}$/.test(signature)
    && verify(null, Buffer.from(payload), publicKey, Buffer.from(signature, 'hex')),
    'Component signature mismatch: ' + archive)
}

// pack.py emits flat USTAR archives. Inspect the version and entry point in
// memory, never extract paths or execute Python supplied by a candidate.
function checkArchive(compressed, prefix, version, entry) {
  const bytes = gunzipSync(compressed, { maxOutputLength: 128 * 1024 ** 2 })
  const names = new Set()
  let offset = 0
  while (offset + 512 <= bytes.length && bytes[offset] !== 0) {
    const head = bytes.subarray(offset, offset + 512)
    const name = head.toString('utf8', 0, 100).split('\0')[0]
    const rawSize = head.toString('ascii', 124, 136).replace(/\0+$/, '').trim()
    const size = Number.parseInt(rawSize, 8)
    const item = name.slice(prefix.length + 1)
    offset += 512
    check(head[156] === 48 && head[345] === 0 && name.startsWith(prefix + '/')
      && /^[a-zA-Z0-9][a-zA-Z0-9_.-]*$/.test(item) && !names.has(item)
      && /^[0-7]+$/.test(rawSize) && size > 0 && offset + size <= bytes.length, 'Unexpected package entry')
    names.add(item)
    if (item === 'VERSION') {
      check(bytes.toString('utf8', offset, offset + size) === version + '\n', 'Package VERSION mismatch')
    }
    offset += Math.ceil(size / 512) * 512
  }
  check(names.has('VERSION') && names.has(entry) && bytes.length >= offset + 1024
    && bytes.subarray(offset).every(n => n === 0), 'Incomplete package')
}

function scriptsFor(m, relay) {
  let hub = readFileSync(new URL('../scripts/install-orbit.sh', import.meta.url), 'utf8')
  for (const [field, value] of [['VERSION', m.version], ['SIZE', m.bytes], ['SHA256', m.sha256]]) {
    const line = new RegExp('^' + field + ' = .+$', 'gm')
    check(hub.match(line)?.length === 1, 'Bootstrap template mismatch: ' + field)
    hub = hub.replace(line, field + ' = ' + JSON.stringify(value))
  }
  const [shell, data, extra] = relay.toString('utf8').split('\n# ORBIT_ARCHIVE_V1\n')
  const checksum = shell.match(/hashlib\.sha256\(data\)\.hexdigest\(\) != '([0-9a-f]{64})'/)?.[1]
  check(shell.includes('import standalone as installer') && !extra && data && !relay.includes(13),
    'Invalid standalone relay script')
  const archive = Buffer.from(data.trim(), 'base64')
  check(archive.toString('base64') === data.trim() && sha(archive) === checksum, 'Invalid relay archive digest')
  checkArchive(archive, 'et-orbit-node-' + m.version, m.version, 'standalone.py')
  return new Map([['install-orbit.sh', Buffer.from(hub.replaceAll('\r\n', '\n'))], ['install-relay.sh', relay]])
}

function writeNew(dir, files) {
  mkdirSync(dir, { mode: 0o700 })
  for (const [name, bytes] of files) {
    const path = join(dir, name)
    writeFileSync(path, bytes, { flag: 'wx', mode: 0o644 })
    check(sha(readFileSync(path)) === sha(bytes), 'Output mismatch: ' + name)
  }
  check(readdirSync(dir).length === files.size, 'Unexpected files in output')
}

function main(args) {
  const [input, output, option] = args
  check(input && output && (args.length === 2 || args.length === 3 && option === '--scripts'),
    'Usage: node release/prepare-public.mjs <candidate> <new-public-dir> [--scripts]')
  const source = realpathSync(input)
  const parent = realpathSync(dirname(resolve(output)))
  const dest = join(parent, basename(resolve(output)))
  const scripts = join(parent, 'scripts')
  for (const dir of option ? [dest, scripts] : [dest]) {
    const rel = relative(source, dir)
    check(isAbsolute(rel) || rel.startsWith('..' + sep), 'Output must be outside the input directory')
    check(!lstatSync(dir, { throwIfNoEntry: false }), 'Output already exists: ' + dir)
  }
  check(!option || relative(dest, scripts) !== '', 'Public and scripts directories must differ')
  const checks = new Map()
  const rows = read(source, 'SHA256SUMS', 64 * 1024).toString('utf8').replace(/\r?\n$/, '').split(/\r?\n/)
  for (const row of rows) {
    const match = /^([a-f0-9]{64})  ([A-Za-z0-9][A-Za-z0-9._-]*)$/.exec(row)
    check(match && !checks.has(match[2]) && match[2] !== 'SHA256SUMS', 'Malformed or duplicate SHA256SUMS entry')
    checks.set(match[2], match[1])
  }
  const signed = read(source, 'hub-update.json', 8192)
  const m = manifest(signed)
  const patch = Number(m.version.split('.')[2])
  const prefix = 'EasyTier-Orbit-' + m.version + '-'
  const setup = prefix + (patch >= 10 ? 'Setup-x64.exe' : 'Lite-Setup-x64.exe')
  const windowsName = prefix + 'win-x64.zip'
  const names = new Set([setup, windowsName, m.archive, 'hub-update.json', sourceName, 'THIRD-PARTY-NOTICES.zip'])
  const nodeName = 'et-orbit-node-' + m.version + '-linux-amd64.tar.gz'
  const managed = patch >= 8
  if (managed) for (const name of [nodeName, 'relay-update.json', 'windows-update.json']) names.add(name)
  if (patch >= 10) {
    for (const name of checks.keys())
      check(names.has(name) || name === 'install-relay.sh', 'Unexpected candidate file: ' + name)
    for (const name of readdirSync(source))
      check(checks.has(name) || name === 'SHA256SUMS', 'Unlisted candidate file: ' + name)
  }
  const files = new Map()
  let relay
  for (const [name, expected] of checks) {
    const limit = patch >= 10 ? (name === setup ? 512 : 128) * 1024 ** 2 : undefined
    const bytes = name === 'hub-update.json' ? signed : read(source, name, limit)
    check(sha(bytes) === expected, 'SHA256SUMS mismatch: ' + name)
    if (names.has(name)) files.set(name, bytes)
    if (name === 'install-relay.sh') relay = bytes
  }
  for (const name of names) check(files.has(name), 'Missing verified file: ' + name)
  const hub = files.get(m.archive)
  check(hub.length === m.bytes && sha(hub) === m.sha256, 'Linux archive differs from signed manifest')
  checkArchive(hub, m.archive.slice(0, -7), m.version, 'quick.py')
  check(sha(files.get(sourceName)) === sourceHash, 'Bundled core source mismatch')
  if (managed) {
    const node = files.get(nodeName)
    verifyComponent(files.get('relay-update.json'), m, 'relay-linux-amd64', nodeName, node, 8)
    verifyComponent(files.get('windows-update.json'), m, 'windows-x64', windowsName, files.get(windowsName), 96)
    checkArchive(node, 'et-orbit-node-' + m.version, m.version, 'relay_update.py')
    if (option) check(relay && relay.toString('utf8').split('\n# ORBIT_ARCHIVE_V1\n')[1]?.trim()
      === node.toString('base64'), 'Installer does not match signed node')
  }
  check(!option || relay, 'Missing verified install-relay.sh')
  const scriptsOutput = option && scriptsFor(m, relay)
  const ordered = [...names].sort((a, b) => a.toLowerCase() < b.toLowerCase() ? -1 : 1)
  files.set('SHA256SUMS', Buffer.from(ordered.map(n => sha(files.get(n)) + '  ' + n + '\n').join('')))
  if (scriptsOutput) writeNew(scripts, scriptsOutput)
  writeNew(dest, files)
  console.log('PASS v' + m.version, m.channel, files.size + ' public files', dest)
  if (scriptsOutput) console.log('PASS 2 repository scripts', scripts)
}

try { main(process.argv.slice(2)) } catch (error) {
  console.error('STOP', error.message)
  process.exitCode = 1
}
