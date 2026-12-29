// Sign a checked Linux hub archive with the maintainer key from stdin.
import { createHash, createPrivateKey, createPublicKey, sign, verify } from 'node:crypto'
import { readFileSync, writeFileSync } from 'node:fs'
import { basename } from 'node:path'
const [archive, channel, output] = process.argv.slice(2)
const match = /^et-orbit-(0\.11\.(?:0|[1-9][0-9]{0,2}))-linux-amd64\.tar\.gz$/.exec(basename(archive || ''))
if (!match || !['preview','stable'].includes(channel) || !output) throw Error('Usage: sign-hub.mjs archive preview|stable hub-update.json')
const key = createPrivateKey({key:Buffer.from(readFileSync(0,'utf8').trim(),'base64'),format:'der',type:'pkcs8'})
if (key.asymmetricKeyType !== 'ed25519') throw Error('Invalid signing key')
const pub = createPublicKey(key)
if (Buffer.from(pub.export({format:'jwk'}).x,'base64url').toString('hex') !== 'd7a8920e5090bb19bd521d91fc4fdda6aa3c2cef8b0f54edb452abfe83cdad3b') throw Error('Wrong hub release key')
const bytes = readFileSync(archive)
if (!bytes.length || bytes.length > 64*1024*1024) throw Error('Release size out of range')
const payload = JSON.stringify({product:'easytier-orbit-hub-linux-amd64',version:match[1],channel,archive:basename(archive),bytes:bytes.length,sha256:createHash('sha256').update(bytes).digest('hex'),db_schema:3,deployment_format:1})
const signature = sign(null,Buffer.from(payload),key)
if (!verify(null,Buffer.from(payload),pub,signature)) throw Error('Self verification failed')
writeFileSync(output,JSON.stringify({payload,signature:signature.toString('hex')})+'\n',{flag:'wx'})
console.log('PASS signed hub manifest',match[1],channel)
