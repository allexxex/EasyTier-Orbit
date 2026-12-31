import test from 'node:test'
import assert from 'node:assert/strict'
import { generateKeyPairSync, verify, createHash } from 'node:crypto'
import { mkdirSync, mkdtempSync, readFileSync, readdirSync, writeFileSync, rmSync, truncateSync } from 'node:fs'
import { gzipSync } from 'node:zlib'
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

// These minimal in-memory fixtures contain only data consumed by checkArchive.
// No test installer or downloaded application is run by the signing stage.
function archive(prefix, version, files) {
  const chunks = []
  for (const file of ['VERSION', ...files]) {
    const header = Buffer.alloc(512)
    const data = Buffer.alloc(512)
    const size = data.write(file === 'VERSION' ? version+'\n' : 'fixture')
    header.write(prefix+'/'+file)
    header.write(size.toString(8).padStart(11,'0'), 124)
    header[156] = 48
    chunks.push(header, data)
  }
  return gzipSync(Buffer.concat([...chunks,Buffer.alloc(1024)]))
}

for (const version of ['0.11.9','0.11.10']) {
  test('Public assets and signed portable updates for v'+version,()=>{
    const root = mkdtempSync(join(tmpdir(),'orbit-public-test-'))
    const pkg = join(root,'candidate')
    const out = join(root,'out')
    const dest = join(out,'public')
    const tools = join(root,'release')
    const hash = bytes => createHash('sha256').update(bytes).digest('hex')
    const { publicKey, privateKey } = generateKeyPairSync('ed25519')
    const pub = Buffer.from(publicKey.export({format:'jwk'}).x,'base64url').toString('hex')
    try {
      for (const dir of [pkg,out,tools,join(root,'scripts')]) mkdirSync(dir)
      const publisher = join(tools,'prepare-public.mjs')
      writeFileSync(publisher,readFileSync(new URL('./prepare-public.mjs',import.meta.url),'utf8').replace(production,pub))
      writeFileSync(join(tools,'windows-bundle.json'),JSON.stringify({
        commit:'a'.repeat(40),source_sha256:hash('source'),
      }))
      writeFileSync(join(root,'scripts','install-orbit.sh'),'VERSION = "0.11.6"\nSIZE = 1\nSHA256 = "old"\n')
      const sign = join(tools,'sign.mjs')
      writeFileSync(sign,source.replace(production,pub))
      const prefix='EasyTier-Orbit-'+version+'-'
      const portable=prefix+'win-x64.zip'
      const full=prefix+'Full-Setup-x64.exe'
      const legacy=prefix+'Lite-Setup-x64.exe'
      const webview=version==='0.11.10'
      const setup=webview ? prefix+'Setup-x64.exe' : legacy
      const put=(name,data)=>writeFileSync(join(pkg,name),data)
      const hub='et-orbit-'+version+'-linux-amd64'
      const node='et-orbit-node-'+version
      const relay=archive(node,version,['relay_update.py','standalone.py'])
      put(hub+'.tar.gz',archive(hub,version,['quick.py']))
      put(node+'-linux-amd64.tar.gz',relay)
      put('install-relay.sh', "import standalone as installer\nhashlib.sha256(data).hexdigest() != '"+
        hash(relay)+"'\n# ORBIT_ARCHIVE_V1\n"+relay.toString('base64')+'\n')
      put('THIRD-PARTY-NOTICES.zip','notices')
      put('EasyTier-aaaaaaa-source.tar.gz','source')
      put(portable,'updater payload')
      put(setup,webview?'setup and WebView2':'legacy setup')
      const result=spawnSync(process.execPath,[sign,pkg,'v'+version,'preview'],{
        input:privateKey.export({format:'der',type:'pkcs8'}).toString('base64'),encoding:'utf8'})
      assert.equal(result.status,0,result.stderr)
      const checksum=()=>put('SHA256SUMS',readdirSync(pkg).filter(n=>n!=='SHA256SUMS')
        .map(n=>hash(readFileSync(join(pkg,n)))+'  '+n+'\n').join(''))
      const run=()=>spawnSync(process.execPath,[publisher,pkg,dest,'--scripts'],{encoding:'utf8'})
      if (webview) {
        rmSync(join(pkg,setup))
        checksum()
        assert.match(run().stderr,/Missing verified file/)
        put(setup,'setup and WebView2')
        for (const extra of [legacy,full]) {
          put(extra,'unexpected installer')
          checksum()
          assert.match(run().stderr,/Unexpected candidate file/)
          rmSync(join(pkg,extra))
        }
        checksum()
        put('unknown.exe','unlisted')
        assert.match(run().stderr,/Unlisted candidate file/)
        rmSync(join(pkg,'unknown.exe'))
        // Oversized sparse files must be rejected by stat before reading.
        for (const [name,mb] of [[setup,512],[portable,128]]) {
          const original=readFileSync(join(pkg,name))
          truncateSync(join(pkg,name),mb*1024**2+1)
          assert.match(run().stderr,/Invalid candidate file/)
          put(name,original)
        }
      }
      checksum()
      const done=run()
      assert.equal(done.status,0,done.stderr)
      const files=readdirSync(dest)
      assert.equal(files.length,10)
      assert.ok(files.includes(setup) && files.includes(portable))
      assert.equal(files.includes(full),false)
      assert.equal(files.includes(legacy),!webview)
      assert.deepEqual(readdirSync(join(out,'scripts')).sort(),['install-orbit.sh','install-relay.sh'])
      const feed=JSON.parse(JSON.parse(readFileSync(join(dest,'windows-update.json'))).payload)
      assert.equal(feed.archive,portable)
      const sums=readFileSync(join(dest,'SHA256SUMS'),'utf8')
      for(const name of files.filter(n=>n!=='SHA256SUMS'))
        assert.ok(sums.includes(hash(readFileSync(join(dest,name)))+'  '+name+'\n'))
    } finally {
      rmSync(root,{recursive:true,force:true})
    }
  })
}
