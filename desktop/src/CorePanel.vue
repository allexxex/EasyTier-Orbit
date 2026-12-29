<script setup lang="ts">
import {
  ArrowLeft,
  Check,
  CircleAlert,
  Cpu,
  Download,
  ExternalLink,
  FolderOpen,
  RefreshCw,
} from '@lucide/vue'
import type { useCore } from './core'

defineProps<{ core: ReturnType<typeof useCore>; installed: boolean; fromSettings: boolean; waiting: number }>()
defineEmits<{ back: []; resume: [] }>()
</script>

<template>
  <section data-testid="core-page">
    <h2>
      <button v-if="fromSettings" aria-label="返回设置" class="icon-btn" @click="$emit('back')">
        <ArrowLeft />
      </button>
      EasyTier 内核
    </h2>
    <div class="runtime" :class="{ ready: !core.needed }" role="status">
      <div class="badge"><Cpu v-if="core.needed" /><Check v-else /></div>
      <div>
        <strong data-testid="core-state">{{ core.label }}</strong>
        <small>EasyTier 2.7.2 · Windows x86_64</small>
      </div>
      <button
        class="icon-btn"
        aria-label="重新检查内核"
        title="重新检查内核"
        data-testid="core-refresh"
        :disabled="!!core.task"
        @click="core.perform('check')"
      >
        <RefreshCw :class="{ spin: core.task === 'check' }" />
      </button>
    </div>
    <p v-if="!core.needed">三个文件均已通过 SHA-256 校验。现在可以连接设备接入地址并报到。</p>
    <p v-else-if="installed">安装版由安装程序管理内核。请重新检查，若文件仍异常，请修复安装。</p>
    <p v-else-if="core.state === 'invalid'">
      已有的 core 目录未通过校验。为保护原文件，Orbit
      不会覆盖它。请将便携版解压到新目录，再从那里导入内核。
    </p>
    <template v-else-if="core.state === 'missing'">
      <button class="primary wide auto" data-testid="core-download" :disabled="!!core.task" @click="core.perform('download')">
        <Download />{{ core.task === 'download' ? '正在下载并校验…' : '从 GitHub 下载并导入 · 40.3 MiB' }}
      </button>
      <button
        class="release-link"
        data-testid="core-release"
        :disabled="!!core.task"
        @click="core.perform('link')"
      >
        手动下载原版压缩包<ExternalLink />
      </button>
      <div class="file-list">
        <span>也可以选择已解压的本地文件夹，需直接包含</span>
        <code>easytier-core.exe</code><code>Packet.dll</code><code>wintun.dll</code>
      </div>
      <p class="note">只导入这三个文件。校验通过后仍需手动连接服务器。</p>
    </template>
    <p v-else>请确认 Orbit 已完整解压到本地磁盘，再重新检查内核。</p>
    <p v-if="core.error" role="alert"><CircleAlert />{{ core.error }}</p>
    <button v-if="!core.needed && waiting" class="outline wide" data-testid="core-resume"
      :disabled="!!core.task" @click="$emit('resume')">恢复上次连接的 {{ waiting }} 台服务器</button>
    <button
      v-if="core.state === 'missing' && !installed"
      class="outline wide"
      data-testid="core-pick"
      :disabled="!!core.task"
      @click="core.perform('import')"
    >
      <FolderOpen />{{ core.task === 'import' ? '等待选择并校验…' : '选择文件夹并导入' }}
    </button>
    <button
      v-else
      class="wide"
      :class="core.needed ? 'outline' : 'primary'"
      data-testid="core-done"
      :disabled="!!core.task"
      @click="$emit('back')"
    >
      {{ fromSettings ? '返回设置' : core.needed ? '返回' : '完成' }}
    </button>
  </section>
</template>

<style scoped>
.wide.auto { margin-top: 0; font-size:13px }
h2,
.runtime,
.file-list {
  display: flex;
  align-items: center;
  gap: 10px;
}
h2 button {
  margin-left: -6px;
}
.runtime {
  padding: 12px;
  border-radius: 12px;
  background: var(--light);
  margin-bottom: 16px;
}
.badge {
  display: grid;
  place-items: center;
  width: 38px;
  height: 38px;
  border-radius: 10px;
  color: var(--blue);
  background: #e8edff;
}
.ready .badge {
  color: #087553;
  background: #dff6ec;
}
.runtime small {
  display: block;
  font-size: 12px;
  margin-top: 2px;
}
.runtime button {
  margin-left: auto;
}
.release-link {
  margin: 6px 0 15px;
  min-height: 25px;
  gap: 5px;
  color: var(--blue);
  font-size: 13px;
}
.release-link:hover {
  color: var(--dark);
}
.release-link svg {
  width: 14px;
}
.file-list {
  gap: 5px;
  flex-wrap: wrap;
}
.file-list span {
  flex-basis: 100%;
  font-size: 12px;
  color: var(--muted);
}
code {
  background: var(--light);
  font:
    12px/1.6 Consolas,
    monospace;
  padding: 2px 5px;
  border-radius: 5px;
  user-select: text;
}
.note {
  margin-top: 12px;
  font-size: 12px;
}
p[role='alert'] {
  display: flex;
  gap: 6px;
  margin: 10px 0 0;
  align-items: flex-start;
  color: #b43238;
}
p[role='alert'] svg {
  margin-top: 2px;
}
.wide {
  margin-top: 18px;
  min-height: 40px;
}
</style>
