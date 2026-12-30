<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { RefreshCw, Download, Settings2 } from '@lucide/vue'
import { call, notice, refresh, ui } from './store'
import type { Settings } from './model'
const props=defineProps<{status:NonNullable<Settings['hub_update']>;owner:boolean}>()
const channel=ref<'stable'|'preview'>(props.status.channel)
const sending=ref(false), localError=ref(''), confirm=ref(false)
const pending=computed(()=>sending.value||['checking','updating','configuring'].includes(props.status.result))
const labels:Record<string,string>={enabled:'已开启',disabled:'已关闭',up_to_date:'已是当前通道最新版本',available:'发现可用签名版本',updated:'升级成功',failed:'上一次操作失败',checking:'正在检查更新',updating:'正在下载或切换主控',configuring:'正在设置定时更新'}
watch(()=>props.status.channel,v=>channel.value=v)
async function request(action:'check'|'apply'|'enable'|'disable'){
  if(!props.owner||!props.status.panel_available||pending.value)return
  if(action==='apply'&&!confirm.value){confirm.value=true;return}
  confirm.value=false;sending.value=true;localError.value=''
  try{
    const result=await call<{accepted:boolean}>('hub-update','POST',{action,channel:channel.value})
    if(!result.accepted)throw Error('更新请求未被受理')
    notice(action==='apply'?'已受理，主控可能短暂断线，完成后重新登录。':'已受理，请稍后查看更新状态。')
    await refresh()
  }catch(e){localError.value=(e as Error).message}
  finally{sending.value=false}
}
</script>
<template>
  <section class="panel pad stack" data-testid="hub-update-panel">
    <h2><Settings2/>面板更新</h2>
    <small>管理主控、Web 面板和本机 EasyTier 内核。中继在下方单独设置。</small>
    <p>当前版本 {{status.version}} · {{status.enabled?'自动更新开启':'自动更新关闭'}} · {{labels[status.result]||'等待检查'}}</p>
    <p v-if="status.available">可用新版本 {{status.available}}</p>
    <p v-if="status.core_version || status.core_available || status.core_result">
      内核 {{status.core_version || '待检查'}}
      <template v-if="status.core_available"> · 可用 {{status.core_available}}</template>
      <template v-else-if="status.core_result"> · {{labels[status.core_result] || '等待检查'}}</template>
    </p>
    <small v-if="status.checked_at">最近检查 {{new Date(status.checked_at*1000).toLocaleString('zh-CN')}}</small>
    <p v-if="status.result==='failed'" class="danger">上次操作失败。下载或签名失败不会停止原主控。</p>
    <p v-if="!owner">只有服务器所有者可以修改更新设置。</p>
    <p v-else-if="!status.panel_available">本机更新控制服务不可用，请完整升级主控。</p>
    <template v-else>
      <label>更新通道<select v-model="channel" :disabled="pending" aria-label="主控更新通道"><option value="stable">稳定版</option><option value="preview">公开测试候选版</option></select></label>
      <div class="row flow">
        <button class="btn" :disabled="pending||ui.busy" @click="request('check')" data-testid="hub-check"><RefreshCw/>检查更新</button>
        <button class="btn" :disabled="pending||ui.busy" @click="request('apply')" data-testid="hub-apply"><Download/>立即更新</button>
        <button class="btn" :disabled="pending||ui.busy" @click="request(status.enabled?'disable':'enable')" data-testid="hub-toggle">{{status.enabled?'关闭自动更新':'开启自动更新'}}</button>
        <button v-if="status.enabled&&channel!==status.channel" class="btn" :disabled="pending||ui.busy" @click="request('enable')">保存更新通道</button>
      </div>
      <div v-if="confirm" class="stack">
        <p>校验通过后，主控、Web 面板及其内核可能短暂重启。本次操作不更新独立中继。</p>
        <div class="row"><button class="btn primary" :disabled="pending" @click="request('apply')" data-testid="hub-confirm">确认立即更新</button><button class="btn" @click="confirm=false">取消</button></div>
      </div>
      <small>自动更新按服务器本地 04:15 后检查，默认关闭；仅安装签名校验通过的新版本。</small>
    </template>
    <p v-if="localError" class="danger" role="alert">{{localError}}</p>
  </section>
</template>
