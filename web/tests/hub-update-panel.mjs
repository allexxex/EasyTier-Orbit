// Offline production browser test for the owner-only hub controls.
import { chromium } from 'playwright-core'
import { fileURLToPath } from 'node:url'
import assert from 'node:assert/strict'
const dist = new URL('../../backend/internal/webui/dist/', import.meta.url)
const base = 'https://panel.example.test'
const browser = await chromium.launch({channel:process.env.UI_BROWSER||'chrome',headless:true})
const context=await browser.newContext({offline:true,serviceWorkers:'block',locale:'zh-CN',viewport:{width:1280,height:900}})
const page=await context.newPage()
page.setDefaultTimeout(7000)
const actions=[], faults=[]
const update={version:'0.11.6',enabled:false,channel:'stable',result:'disabled',panel_available:true}
let owner=true, token='fixture-owner'
const device='aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa'
const settings={quick_setup:true,registration_password_required:false,device_url:'',lab:false,peers:[],relay_status:[],relay_maintenance:[],relay_maintenance_revision:'revision-fixture',subnet_pool:'10.72.0.0/16',config_server:'',relay_transport:'tcp',ttl_seconds:86400,hub_update:update}
const fleetActions=[]
const fleet=settings.relay_update={enabled:false,channel:'stable',busy:false,nodes:[
 {endpoint:'10.23.45.6:21010',bound:true,online:true,version:'0.11.8',core_version:'2.6.4',result:'idle',last_seen:1700000000},
 {endpoint:'10.23.45.7:21010',bound:true,online:false,version:'0.11.8',core_version:'2.7.2',result:'rolled_back'},
 {endpoint:'10.23.45.8:21010',bound:false,online:false,version:'',core_version:'',result:''},
]}
update.core_version='2.6.4'
update.core_available='2.7.2'
update.core_result='available'
page.on('pageerror',e=>faults.push(e.message))
await page.route('**/*',async route=>{
 const req=route.request(),url=new URL(req.url())
 if(url.origin!==base){faults.push('wrong origin');return route.abort()}
 if(url.pathname==='/'||/^\/assets\/[\w.-]+$/.test(url.pathname))
  return route.fulfill({path:fileURLToPath(new URL(url.pathname==='/'?'index.html':url.pathname.slice(1),dist))})
 const path=url.pathname.replace('/api/admin/','')
 if(path==='login'){
  const body=req.postDataJSON();owner=!body.device_id;token=owner?'fixture-owner':'fixture-device'
  return route.fulfill({json:{token,owner,must_change_password:false}})
 }
 if(req.headers().authorization!=='Bearer '+token){faults.push('wrong auth');return route.fulfill({status:401,json:{error:'unauthorized'}})}
 if(path==='rooms'||path==='devices'||path==='audit')return route.fulfill({json:[]})
 if(path==='settings')return route.fulfill({json:settings})
 if(path==='relay-networks')return route.fulfill({json:{pool_enabled:true,available:30,networks:[]}})
 if(path==='tls')return route.fulfill({json:{bootstrap:true,hosts:['localhost'],sha256:'1'.repeat(64),expires_at:'2030-01-01T10:00:00Z'}})
 if(path==='logout')return route.fulfill({status:204})
 if(path==='relay-update'){
  if(!owner){faults.push('device attempted fleet update');return route.fulfill({status:403,json:{error:'forbidden'}})}
  const body=req.postDataJSON();fleetActions.push(body)
  if(body.action==='enable'){fleet.enabled=true;fleet.channel=body.channel}
  if(body.action==='disable'){fleet.enabled=false}
  if(body.action==='check'){fleet.nodes[0].result='available';fleet.nodes[0].core_available='2.7.2'}
  if(body.action==='apply'){fleet.busy=true;fleet.nodes[0].pending='apply';fleet.nodes[1].pending='apply';fleet.nodes[0].running=true}
  if(body.action==='cancel'){fleet.busy=false;delete fleet.nodes[0].pending;delete fleet.nodes[1].pending;fleet.nodes[0].result='updated'}
  return route.fulfill({status:202,json:{accepted:true,queued:2}})
 }
 if(path==='hub-update'){
  if(!owner){faults.push('device attempted update');return route.fulfill({status:403,json:{error:'forbidden'}})}
  const body=req.postDataJSON();actions.push(body)
  if(body.action==='enable'){update.enabled=true;update.channel=body.channel;update.result='enabled'}
  if(body.action==='disable'){update.enabled=false;update.result='disabled'}
  if(body.action==='check'){update.result='available';update.available='0.11.7'}
  if(body.action==='apply'){update.result='updated';update.available=undefined}
  return route.fulfill({status:202,json:{accepted:true}})
 }
 return route.fulfill({status:404,json:{error:'not_found'}})
})
try{
 await page.goto(base)
 await page.getByLabel('管理员密码',{exact:true}).fill('fixture-password')
 await page.getByRole('button',{name:'登录',exact:true}).click()
 await page.getByRole('button',{name:'全局设置',exact:true}).click()
 const panel=page.getByTestId('hub-update-panel')
 await panel.waitFor()
 await panel.getByRole('heading',{name:'面板更新'}).waitFor()
 await panel.getByText(/内核 2.6.4.*可用 2.7.2/).waitFor()
 const relayPanel=page.getByTestId('relay-update-panel')
 await relayPanel.getByRole('heading',{name:'中继更新'}).waitFor()
 assert.equal(await relayPanel.getByTestId('relay-update-node').count(),3)
 await relayPanel.getByText('未接入更新',{exact:true}).waitFor()
 await relayPanel.getByText('已回退',{exact:true}).waitFor()
 await relayPanel.getByTestId('fleet-check').click()
 await relayPanel.getByText('有可用更新',{exact:true}).waitFor()
 await relayPanel.getByLabel('中继更新通道').selectOption('preview')
 await relayPanel.getByTestId('fleet-toggle').click()
 await relayPanel.getByText(/自动更新开启/).waitFor()
 await relayPanel.getByTestId('fleet-apply').click()
 assert.equal(fleetActions.length,2)
 await page.setViewportSize({width:320,height:720})
 await relayPanel.getByTestId('fleet-confirm').scrollIntoViewIfNeeded()
 assert.ok(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth),'mobile update controls overflow')
 assert.ok(await relayPanel.evaluate(el=>el.scrollWidth<=el.clientWidth),'mobile fleet panel overflow')
 await page.setViewportSize({width:1280,height:900})
 await relayPanel.getByTestId('fleet-confirm').click()
 await relayPanel.getByText('等待更新',{exact:true}).waitFor()
 assert.equal(await relayPanel.getByTestId('fleet-apply').isEnabled(),false)
 await relayPanel.getByTestId('fleet-cancel').click()
 await relayPanel.getByText('更新成功',{exact:true}).waitFor()
 await relayPanel.getByTestId('fleet-toggle').click()
 await relayPanel.getByText(/自动更新关闭/).waitFor()
 assert.deepEqual(fleetActions,[{action:'check',channel:'stable'},{action:'enable',channel:'preview'},{action:'apply',channel:'preview'},{action:'cancel',channel:'preview'},{action:'disable',channel:'preview'}])
 await panel.getByTestId('hub-check').click()
 await page.waitForFunction(()=>document.body.innerText.includes('可用新版本 0.11.7'))
 await panel.getByLabel('主控更新通道').selectOption('preview')
 await panel.getByTestId('hub-toggle').click()
 await panel.getByText(/自动更新开启/).waitFor()
 await panel.getByTestId('hub-apply').click()
 assert.equal(actions.length,2)
 await panel.getByTestId('hub-confirm').click()
 await panel.getByText(/更新成功|升级成功/).waitFor()
 await panel.getByTestId('hub-toggle').click()
 await panel.getByText(/自动更新关闭/).waitFor()
 assert.deepEqual(actions,[{action:'check',channel:'stable'},{action:'enable',channel:'preview'},{action:'apply',channel:'preview'},{action:'disable',channel:'preview'}])
 await page.evaluate(()=>sessionStorage.clear())
 await page.reload()
 await page.getByLabel('使用服务器所有者密码（部署/应急管理）').uncheck()
 await page.getByLabel('设备 ID').fill(device)
 await page.getByLabel('管理员密码',{exact:true}).fill('fixture-device-password')
 await page.getByRole('button',{name:'登录',exact:true}).click()
 await page.getByRole('button',{name:'全局设置',exact:true}).click()
 await panel.waitFor()
 await panel.getByText('只有服务器所有者可以修改更新设置。').waitFor()
 assert.equal(await panel.getByTestId('hub-check').count(),0)
 assert.equal(await panel.getByTestId('hub-apply').count(),0)
 await relayPanel.getByText('只有服务器所有者可以修改中继更新设置。').waitFor()
 assert.equal(await relayPanel.getByRole('button').count(),0)
 assert.deepEqual(faults,[])
 console.log('PASS hub + relay fleet, core status, mobile layout, owner controls, cancellation and read-only device admins')
}finally{await browser.close()}

