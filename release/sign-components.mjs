// Only the approved signing step receives this input on stdin. No network,
// plugins, package installation, shell invocation or execution of build outputs.
import { createHash, createPrivateKey, createPublicKey, sign, verify } from 'node:crypto'
import { lstatSync, readFileSync, writeFileSync } from 'node:fs'
import { join } from 'node:path'

const [folder, tag, channel] = process.argv.slice(2)
if (!/^v0\.11\.(?:0|[1-9][0-9]{0,2})$/.test(tag) || !['preview','stable'].includes(channel))
  throw Error('Expected release directory, v0.11.x and preview|stable')
const version = tag.slice(1)
const secret = Buffer.from(readFileSync(0, 'utf8').trim(), 'base64')
const key = createPrivateKey({key:secret,format:'der',type:'pkcs8'})
secret.fill(0)
const pub = createPublicKey(key)
if (key.asymmetricKeyType !== 'ed25519' ||
    Buffer.from(pub.export({format:'jwk'}).x,'base64url').toString('hex') !== 'd7a8920e5090bb19bd521d91fc4fdda6aa3c2cef8b0f54edb452abfe83cdad3b')
  throw Error('Signing key does not match the installed clients')
for (const [name, product, archive, max] of [
  ['hub', 'hub-linux-amd64', 'et-orbit-'+version+'-linux-amd64.tar.gz', 64],
  ['relay', 'relay-linux-amd64', 'et-orbit-node-'+version+'-linux-amd64.tar.gz', 8],
  ['windows', 'windows-x64', 'EasyTier-Orbit-'+version+'-win-x64.zip', 96],
]) {
  const file = join(folder, archive)
  const info = lstatSync(file)
  if (!info.isFile() || !info.size || info.size > max * 1024**2) throw Error('Invalid archive')
  const data = readFileSync(file)
  const payload = JSON.stringify({
    product:'easytier-orbit-'+product, version, channel, archive, bytes:data.length,
    sha256:createHash('sha256').update(data).digest('hex'),
    ...(name === 'hub' ? {db_schema:3,deployment_format:2} : {}),
  })
  const signature = sign(null,Buffer.from(payload),key)
  if (!verify(null,Buffer.from(payload),pub,signature)) throw Error('Signature mismatch')
  writeFileSync(join(folder,name+'-update.json'),JSON.stringify({payload,signature:signature.toString('hex')})+'\n',{flag:'wx'})
  console.log('PASS',name,tag,channel)
}
