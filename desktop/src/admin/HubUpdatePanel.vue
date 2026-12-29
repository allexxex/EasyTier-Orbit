<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { RadioTower, RefreshCw, Download } from '@lucide/vue'
import type { Settings, Mutation } from './types'
const props=defineProps<{status:NonNullable<Settings['hub_update']>;owner:boolean;busy:boolean;mutate:Mutation}>()
const channel=ref<'stable'|'preview'>(props.status.channel),confirm=ref(false)
watch(()=>props.status.channel,v=>channel.value=v)
const pending=computed(()=>props.busy||['checking','updating','configuring'].includes(props.status.result))
const labels:Record<string,string>={enabled:'已开启',disabled:'已关闭',up_to_date:'已是最新版本',available:'发现新版本',updated:'更新成功',failed:'更新失败',checking:'检查中',updating:'更新中',configuring:'设置中'}
async function request(action:'check'|'apply'|'enable'|'disable'){
  if(!props.owner||!props.status.panel_available||pending.value)return
  if(action==='apply'&&!confirm.value){confirm.value=true;return}
  confirm.value=false
  await props.mutate('hub-update','POST',{action,channel:channel.value})
}
</script>
<template>
  <section class="section-box">
    <h3><RadioTower/>主控与 Web 更新</h3>
    <p>{{status.version}} · {{status.enabled?'自动更新开启':'自动更新关闭'}} · {{labels[status.result]||'等待检查'}}</p>
    <p v-if="status.available">发现新版本 {{status.available}}</p>
    <p v-if="!owner">只有服务器所有者可操作。</p>
    <p v-else-if="!status.panel_available">服务器更新控制服务尚未就绪。</p>
    <template v-else>
      <label>更新通道<select v-model="channel" :disabled="pending"><option value="stable">稳定版</option><option value="preview">测试候选版</option></select></label>
      <div class="admin-controls" style="flex-wrap:wrap">
        <button class="outline" :disabled="pending" @click="request('check')"><RefreshCw/>检查更新</button>
        <button class="outline" :disabled="pending" @click="request('apply')"><Download/>立即更新</button>
        <button class="outline" :disabled="pending" @click="request(status.enabled?'disable':'enable')">{{status.enabled?'关闭自动更新':'开启自动更新'}}</button>
        <button v-if="status.enabled&&channel!==status.channel" class="outline" :disabled="pending" @click="request('enable')">保存通道</button>
      </div>
      <div v-if="confirm"><p>立即更新可能短暂中断主控连接，校验通过后才执行。</p><button class="outline" :disabled="pending" @click="request('apply')">确认立即更新</button><button class="outline" @click="confirm=false">取消</button></div>
    </template>
  </section>
</template>
