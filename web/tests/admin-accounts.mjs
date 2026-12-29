// Offline browser regression for the device-specific initial password flow.
import { chromium } from 'playwright-core'
import { fileURLToPath } from 'node:url'
import assert from 'node:assert/strict'
const dist = new URL('../../backend/internal/webui/dist/', import.meta.url)
const base = 'https://console.example.test'
const deviceId='aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa'
const initial='a'.repeat(32), replacement='testing-new-password-01'
const browser=await chromium.launch({channel:process.env.UI_BROWSER||'chrome',headless:true})
const context=await browser.newContext({offline:true,serviceWorkers:'block', locale:'zh-CN'})
const page=await context.newPage()
page.setDefaultTimeout(6000)
let restricted=true, active='', changed=0, read=0, loginCount=0
const faults=[]
page.on('pageerror',e=>faults.push(e.message))
await page.addInitScript(()=>{
  window.PasswordCredential=class { constructor(fields){ Object.assign(this,fields) } }
  Object.defineProperty(navigator,'credentials',{value:{
    async store(value) {window.testSaved={id:value.id,password:value.password};return value},
    async get(){return window.testSaved||null}
  }})
})
await page.route('**/*',async route=>{
  const req=route.request(),url=new URL(req.url())
  if(url.origin!==base){faults.push('unexpected origin');return route.abort()}
  if(url.pathname==='/'||/^\/assets\/[\w.-]+$/.test(url.pathname))
    return route.fulfill({path:fileURLToPath(new URL(url.pathname==='/'?'index.html':url.pathname.slice(1),dist))})
  const path=url.pathname.replace('/api/admin/','')
  if(path==='login'){
    loginCount++
    const data=req.postDataJSON()
    if(data.device_id!==deviceId||data.password!==(restricted?initial:replacement)) return route.fulfill({status:401,json:{error:'unauthorized'}})
    active=restricted?'device-initial':'device-ready'
    return route.fulfill({json:{token:active,owner:false,must_change_password:restricted}})
  }
  if(req.headers().authorization!=='Bearer '+active){faults.push('wrong session');return route.fulfill({status:401,json:{error:'unauthorized'}})}
  if(path==='device-password'){
    const data=req.postDataJSON()
    assert.equal(restricted,true);assert.equal(data.current_password,initial);assert.equal(data.new_password,replacement)
    restricted=false;changed++;return route.fulfill({status:204})
  }
  if(restricted){faults.push('restricted account called '+path);return route.fulfill({status:403,json:{error:'admin_password_change_required'}})}
  read++
  if(path==='rooms'||path==='devices'||path==='audit')return route.fulfill({json:[]})
  if(path==='settings')return route.fulfill({json:{peers:[],quick_setup:true,relay_transport:'tcp',registration_password_required:false,relay_status:[],subnet_pool:'10.72.0.0/16',ttl_seconds:86400}})
  if(path==='relay-networks')return route.fulfill({json:{pool_enabled:true,available:30,networks:[]}})
  return route.fulfill({status:404,json:{error:'not_found'}})
})
try{
  await page.goto(base)
  await page.getByLabel('使用服务器所有者密码（部署/应急管理）').uncheck()
  await page.getByLabel('设备 ID').fill(deviceId)
  await page.getByLabel('管理员密码',{exact:true}).fill(initial)
  await page.getByLabel('记住密码（由浏览器安全保存）').check()
  await page.getByRole('button',{name:'登录',exact:true}).click()
  await page.getByRole('heading',{name:'首次登录：修改初始密码'}).waitFor()
  assert.equal(read,0)
  assert.equal(await page.evaluate(()=>window.testSaved),undefined)
  await page.getByLabel('当前初始密码').fill(initial)
  await page.getByLabel('新密码',{exact:true}).fill(replacement)
  await page.getByLabel('确认新密码').fill(replacement)
  await page.getByRole('button',{name:'保存新密码'}).click()
  await page.getByRole('heading',{name:'房间大厅'}).waitFor()
  await page.waitForFunction(()=>window.testSaved?.id==='aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa')
  assert.equal(changed,1); assert.equal(loginCount,2); assert.ok(read>=3)
  assert.deepEqual(await page.evaluate(()=>window.testSaved),{id:deviceId,password:replacement})
  assert.equal(await page.evaluate(([a,b])=>[JSON.stringify(localStorage),JSON.stringify(sessionStorage)].some(s=>s.includes(a)||s.includes(b)),[initial,replacement]),false)
  assert.deepEqual(faults,[])
  console.log('PASS restricted initial device login, forced change, correct re-login, OS-browser password manager opt-in and no Web storage of password')
}finally{await browser.close()}

