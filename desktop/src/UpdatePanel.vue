<script setup lang="ts">
import { computed, ref } from 'vue'
import { ArrowLeft, ArrowUpCircle, Download, RefreshCw, LoaderCircle, Check } from '@lucide/vue'
import { demo } from './api'
import { version } from './health'
import type { useUpdates } from './updates'

const props = defineProps<{ updates: ReturnType<typeof useUpdates> }>()
defineEmits<{ back: [] }>()
const confirm = ref(false)
function install() {
  confirm.value = false
  void props.updates.perform('install')
}
const info = computed(() => props.updates.state)
const title = computed(() => {
  const u = props.updates
  if (u.launched) return demo ? '演示结束，没有安装软件' : '已启动安装程序'
  if (u.busy)
    return {
      status: '读取更新状态…',
      check: '检查更新…',
      download: '下载并校验中…',
      install: '准备安装…',
    }[u.busy]
  if (!info.value) return '无法读取更新状态'
  if (!info.value.configured) return '此版本未配置更新源'
  if (info.value.ready) return '更新已就绪'
  if (info.value.version) return '发现新版本'
  return u.checked && !u.error ? '已是最新版本' : '检查新版本'
})
</script>

<template>
  <section data-testid="updates-page">
    <h2>
      <button aria-label="返回设置" class="icon-btn" @click="$emit('back')"><ArrowLeft /></button>
      软件更新
    </h2>
    <div class="edition">
      <LoaderCircle v-if="updates.busy" class="spin" />
      <Check v-else-if="info?.ready" />
      <ArrowUpCircle v-else />
      <div aria-live="polite">
        <strong>{{ title }}</strong>
        <p>
          当前版本 {{ version }}<template v-if="info?.version"> · 新版本 {{ info.version }}</template>
        </p>
      </div>
    </div>
    <p v-if="demo" class="hint">演示模式仅模拟更新，不会下载或安装。</p>
    <p v-else-if="info && !info.configured" class="hint">
      请从原发布渠道获取新版本。此客户端不会自动联系更新服务器。
    </p>
    <p v-if="updates.error" role="alert">{{ updates.error }}</p>
    <template v-if="confirm && info?.ready">
      <p class="hint">
        确认安装 {{ info.version }}？客户端将退出，房间连接可能短暂中断。请先结束正在进行的游戏。
      </p>
      <div class="mode-actions">
        <button class="outline" @click="confirm = false" data-testid="update-cancel">取消</button>
        <button class="primary" data-testid="update-confirm" @click="install">
          确认安装
        </button>
      </div>
    </template>
    <template v-else-if="!updates.launched">
      <div class="option">
        <span
          ><strong>自动检查并下载</strong><small>启动时及每 6 小时检查一次，安装前询问</small></span
        >
        <button
          class="switch"
          role="switch"
          :aria-checked="updates.automatic"
          aria-label="自动检查并下载"
          :disabled="!info?.configured || !!updates.busy"
          data-testid="update-auto"
          @click="updates.toggle"
        >
          <i />
        </button>
      </div>
      <button
        v-if="!info"
        class="outline wide"
        :disabled="!!updates.busy"
        @click="updates.perform('status')"
      >
        重试
      </button>
      <div v-else-if="info.configured" class="mode-actions">
        <button
          :class="info.version ? 'outline' : 'primary wide'"
          data-testid="check-update"
          :disabled="!!updates.busy"
          @click="updates.perform('check')"
        >
          <RefreshCw />检查更新
        </button>
        <button
          v-if="info.ready"
          class="primary"
          data-testid="update-install"
          :disabled="!!updates.busy"
          @click="confirm = true"
        >
          立即安装
        </button>
        <button
          v-else-if="info.version"
          class="primary"
          data-testid="update-download"
          :disabled="!!updates.busy"
          @click="updates.perform('download')"
        >
          <Download />下载 {{ (info.bytes / 1048576).toFixed(1) }} MB
        </button>
      </div>
    </template>
  </section>
</template>

<style scoped>
h2,
.edition {
  display: flex;
  align-items: center;
  gap: 10px;
}
h2 button {
  margin-left: -6px;
}
.edition {
  gap: 14px;
  padding: 18px;
  border-radius: 12px;
  background: var(--light);
}
.edition svg {
  color: var(--blue);
  width: 28px;
  height: 28px;
}
.edition p {
  font-size: 12px;
  margin-top: 3px;
}
.option {
  margin-top: 12px;
  padding: 8px 0;
  border: 0;
}
.mode-actions {
  margin-top: 16px;
}
.wide {
  margin: 0;
}
</style>
