// Offline publisher tool. Never start the installer and never accept private
// material in an argument, the environment, latest.json or a console message.
import { createHash, createPrivateKey, createPublicKey, sign, verify } from 'node:crypto'
import { execFileSync } from 'node:child_process'
import { createReadStream, lstatSync, readFileSync, realpathSync, writeFileSync } from 'node:fs'
import { basename, dirname, join, resolve } from 'node:path'
import { fileURLToPath } from 'node:url'
import { parseArgs } from 'node:util'

const product = 'easytier-orbit-windows-x64'
const tools = fileURLToPath(new URL('../../.tools/orbit-vm/7z/', import.meta.url))
const launcher = join(tools, '7z.exe')
const limit = 768 * 1024 * 1024
const hex32 = /^[a-f0-9]{64}$/
const fail = (code) => { throw new FeedError(code) }
class FeedError extends Error {}
const hash = () => createHash('sha256')
const seconds = () => Math.floor(Date.now() / 1000)

function checkVersion(version) {
  if (!/^(0|[1-9]\d{0,4})\.(0|[1-9]\d{0,4})\.(0|[1-9]\d{0,4})$/.test(version)
    || version.split('.').some((x) => Number(x) > 65535)) fail('version')
}
function plainFile(input, max) {
  if (!input || /^(?:\\\\|\/\/)/.test(input)) fail('local_file')
  const path = resolve(input)
  const stat = lstatSync(path)
  if (!stat.isFile() || stat.size < 1 || stat.size > max || realpathSync.native(path) !== path)
    fail('local_file')
  return path
}
function readSmall(input, limit) {
  return readFileSync(plainFile(input, limit))
}
function checkLayout(file, version) {
  // Same pinned inspection tool as installer/build.py. The NSIS loader is
  // 32-bit. Confirm the x64 setup description, version and bundled WebView.
  for (const [name, digest] of [
    ['7z.exe', 'dc0493429fe28136fcb177a0e77c9875cbb3b0bff5f2f8eeba4df302e98cef76'],
    ['7z.dll', '500db9eb17f3c21b729ba41dd02ecfe1823da05028c7e4ba129084cc74cc364e'],
  ]) {
    if (hash().update(readSmall(join(tools, name), 8 * 1024 * 1024)).digest('hex') !== digest)
      fail('inspection_tool')
  }
  const listing = execFileSync(launcher, ['l', '-slt', '-sccUTF-8', file], {
    windowsHide: true, cwd: tools, encoding: 'utf8', timeout: 30000,
    stdio: ['ignore', 'pipe', 'ignore'], maxBuffer: 4096 * 1024,
  }).split(/\r?\n/)
  if (!listing.includes('Type = Nsis')) fail('not_nsis')
  const prefix = 'Path = $INSTDIR.' + version + '.installing\\'
  for (const entry of ['Runtime\\msedgewebview2.exe', 'core\\easytier-core.exe', 'core\\wintun.dll', 'core\\Packet.dll', 'easytier-orbit.exe', 'Uninstall.exe']) {
    if (listing.filter((line) => line === prefix + entry).length !== 1) fail('not_offline_installer')
  }
}

export async function inspect(input, version) {
  checkVersion(version)
  const path = plainFile(input, limit)
  const name = basename(path)
  if (name !== 'EasyTier-Orbit-' + version + '-Setup-x64.exe') fail('filename')
  const sidecar = readSmall(path + '.sha256', 256).toString('utf8').replace(/\r\n$/, '\n')
  if (!hex32.test(sidecar.slice(0,64)) || sidecar.slice(64) !== '  ' + name + '\n') fail('sidecar')
  const digest = hash()
  let bytes = 0
  const head = Buffer.alloc(512 * 1024)
  for await (const block of createReadStream(path)) {
    if (bytes < head.length) block.copy(head, bytes)
    bytes += block.length
    if (bytes > limit) fail('size')
    digest.update(block)
  }
  const sha256 = digest.digest('hex')
  if (sha256 !== sidecar.slice(0,64)) fail('sha256')
  const pe = head.readUInt32LE(60)
  const fixed = head.indexOf(Buffer.from('bd04effe', 'hex'))
  if (head.readUInt16LE() !== 0x5a4d || pe > head.length - 6 ||
    head.readUInt32LE(pe) !== 0x4550 || head.readUInt16LE(pe+4) !== 0x14c ||
    fixed < 0 || fixed > head.length-24 ||
    !head.includes(Buffer.from('EasyTier Orbit ' + version + ' x64', 'utf16le'))) fail('installer')
  for (const i of [fixed+8, fixed+16]) {
    if ([i+2,i,i+6].map((pos) => head.readUInt16LE(pos)).join('.') !== version || head.readUInt16LE(i+4) !== 0)
      fail('version')
  }
  checkLayout(path, version)
  return {version, bytes, sha256}
}

export function envelope({version, bytes, sha256}, pem, pinned, days, now=seconds()) {
  checkVersion(version)
  if (!Number.isSafeInteger(bytes) || bytes < 1 || bytes > limit || !hex32.test(sha256)) fail('metadata')
  if (!Number.isInteger(days) || days < 1 || days > 31) fail('days')
  if (!hex32.test(pinned)) fail('public_key')
  const privateKey = createPrivateKey({ key: pem, format: 'pem' })
  if (privateKey.asymmetricKeyType !== 'ed25519') fail('key_type')
  const publicKey = createPublicKey(privateKey)
  const jwk = publicKey.export({ format:'jwk' })
  if (Buffer.from(jwk.x, 'base64url').toString('hex') !== pinned) fail('key_mismatch')
  const release = JSON.stringify({product, version, bytes, sha256, expires: now + days * 86400})
  const raw = Buffer.from(release, 'utf8')
  const signature = sign(null, raw, privateKey)
  if (!verify(null,raw,publicKey,signature)) fail('signature')
  return JSON.stringify({ release, signature: signature.toString('hex') }) + '\n'
}
export function writeFeed(folder, data) {
  writeFileSync(join(folder, 'latest.json'), data, { encoding:'utf8', flag:'wx' })
}

async function main() {
  const {values} = parseArgs({ options: {
    setup:{type:'string'}, 'key-file':{type:'string'}, days:{type:'string',default:'14'},
  }})
  const pinned = process.env.ORBIT_UPDATE_KEY
  if (!hex32.test(pinned)) fail('public_key')
  if (!/^(?:[1-9]|[12]\d|3[01])$/.test(values.days)) fail('days')
  const version = JSON.parse(readFileSync(new URL('../package.json',import.meta.url),'utf8')).version
  const meta = await inspect(values.setup, version)
  const out = dirname(resolve(values.setup))
  const keyPath = plainFile(values['key-file'],16384)
  if (keyPath.toLowerCase().startsWith(out.toLowerCase()+ (process.platform === 'win32' ? '\\':'/'))) fail('key_in_release_dir')
  const pem = readFileSync(keyPath)
  try {
    writeFeed(out,envelope(meta,pem,pinned,Number(values.days)))
  } finally {
    pem.fill(0)
  }
  console.log('PASS EasyTier Orbit ' + version + ' latest.json')
}

if (process.argv[1] && resolve(process.argv[1]) === fileURLToPath(import.meta.url)) {
  try { await main() }
  catch (e) {
    // Don't surface raw exception text, file paths or command arguments.
    const reason = e instanceof FeedError ? e.message : e?.code === 'EEXIST' ? 'already_exists' : 'invalid_input_or_io'
    console.error('FAIL release_feed_' + reason)
    process.exitCode = 1
  }
}
