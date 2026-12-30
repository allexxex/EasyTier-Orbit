import test from 'node:test'
import assert from 'node:assert/strict'
import { generateKeyPairSync, verify, createHash } from 'node:crypto'
import { mkdtempSync, readFileSync, writeFileSync, rmSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { spawnSync } from 'node:child_process'

const source=readFileSync(new URL('./sign-components.mjs',import.meta.url),'utf8')
const production='d7a8920e5090bb19bd521d91fc4fdda6aa3c2cef8b0f54edb452abfe83cdad3b'
test('Sign all three exact payloads using a disposable fixture. Production refuses the fixture key.',()=>{
  const { publicKey, privateKey } = generateKeyPairSync('ed25519')
  const sandbox=mkdtempSync(join(tmpdir(),'orbit-sign-test-'))
  const pub=Buffer.from(publicKey.export({format:'jwk'}).x,'base64url').toString('hex')
  const file=join(sandbox,'sign.mjs')
  const run=()=>spawnSync(process.execPath,[file,sandbox,'v0.11.8','preview'],{
    input:privateKey.export({format:'der',type:'pkcs8'}).toString('base64'),encoding:'utf8'})
  const entries=[
    ['hub','hub-linux-amd64','et-orbit-0.11.8-linux-amd64.tar.gz'],
    ['relay','relay-linux-amd64','et-orbit-node-0.11.8-linux-amd64.tar.gz'],
    ['windows','windows-x64','EasyTier-Orbit-0.11.8-win-x64.zip'],
  ]
  try {
    for(const [name,,archive] of entries) writeFileSync(join(sandbox,archive),name)
    writeFileSync(file,source)
    assert.notEqual(run().status,0)
    writeFileSync(file,source.replace(production,pub))
    const result=run()
    assert.equal(result.status,0,result.stderr)
    for(const [name,product,archive] of entries) {
      const {payload,signature}=JSON.parse(readFileSync(join(sandbox,name+'-update.json')))
      assert.equal(verify(null,Buffer.from(payload),publicKey,Buffer.from(signature,'hex')),true)
      assert.equal(verify(null,Buffer.from(payload+' '),publicKey,Buffer.from(signature,'hex')),false)
      assert.deepEqual(JSON.parse(payload),{
        product:'easytier-orbit-'+product,version:'0.11.8',channel:'preview',archive,bytes:name.length,
        sha256:createHash('sha256').update(name).digest('hex'),
        ...(name==='hub'?{db_schema:3,deployment_format:2}:{}),
      })
    }
    assert.notEqual(run().status,0,'signatures are never replaced in place')
  } finally { rmSync(sandbox,{recursive:true,force:true}) }
})
