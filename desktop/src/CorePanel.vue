<script setup lang="ts">
import { ref } from 'vue'
import {
  ArrowLeft,
  Check,
  ChevronRight,
  CircleAlert,
  Cpu,
  Download,
  ExternalLink,
  FolderOpen,
  History,
  Layers,
  RefreshCw,
} from '@lucide/vue'
import type { useCore } from './core'
import CoreVersions from './CoreVersions.vue'
import { demo } from './api'

const props = defineProps<{
  core: ReturnType<typeof useCore>
  installed: boolean
  fromSettings: boolean
  waiting: number
  connected?: boolean
}>()
defineEmits<{ back: []; resume: [] }>()
const manage = ref(false)
function enter() {
  if (props.installed || demo || props.core.task) return
  props.core.error = ''
  manage.value = true
}
</script>

<template>
  <section data-testid="core-page">
    <CoreVersions
      v-if="manage && !installed"
      :core="core"
      :connected="!!connected"
      @back="manage = false"
    />
    <template v-else>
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
          <small v-if="core.version === 'custom'"
            >自定义 · {{ core.active?.digest.slice(0, 10) }} · x64</small
          >
          <small v-else-if="core.version">EasyTier {{ core.version }} · Windows x86_64</small>
          <small v-else-if="core.state === 'missing'">默认版本 2.7.2 · Windows x86_64</small>
          <small v-else>Windows x86_64</small>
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
      <p v-if="core.lastRollback" class="rollback" data-testid="core-last-rollback" role="status">
        <History />上次启动异常，已自动回退。请核对当前版本。
      </p>
      <p v-if="!core.needed">
        {{
          core.version === 'custom' ? '当前使用自行导入的内核。' : '内核文件已通过 SHA-256 校验。'
        }}
        {{ installed ? '内核由安装程序管理。' : connected ? '断开所有服务器后可切换内核。' : '现在可以连接服务器并报到。' }}
      </p>
      <p v-else-if="installed">安装版由安装程序管理内核。请重新检查，若文件仍异常，请修复安装。</p>
      <p v-else-if="core.state === 'invalid'">
        已有的内核未通过校验。Orbit 不会覆盖原文件，请检查原目录或切换到其他已验证版本。
      </p>
      <template v-else-if="core.state === 'missing'">
        <button
          class="primary wide auto"
          data-testid="core-download"
          :disabled="!!core.task || connected"
          @click="core.perform('download')"
        >
          <Download />{{
            core.task === 'download' ? '正在下载并校验…' : '从 GitHub 下载并导入 · 40.3 MiB'
          }}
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
          <span>也可选择解压后的 2.7.2 文件夹，需直接包含</span>
          <code>easytier-core.exe</code><code>Packet.dll</code><code>wintun.dll</code>
        </div>
        <p class="note">
          {{
            connected
              ? '断开所有服务器后可导入内核。'
              : '只导入这三个文件。校验通过后仍需手动连接服务器。'
          }}
        </p>
      </template>
      <p v-else>请确认 Orbit 已完整解压到本地磁盘，再重新检查内核。</p>
      <p v-if="core.error" role="alert"><CircleAlert />{{ core.error }}</p>
      <button
        v-if="!core.needed && waiting"
        class="outline wide"
        data-testid="core-resume"
        :disabled="!!core.task"
        @click="$emit('resume')"
      >
        恢复上次连接的 {{ waiting }} 台服务器
      </button>
      <button
        v-if="core.state === 'missing' && !installed"
        class="outline wide"
        data-testid="core-pick"
        :disabled="!!core.task || connected"
        @click="core.perform('import')"
      >
        <FolderOpen />{{ core.task === 'import' ? '等待选择并校验…' : '选择文件夹并导入' }}
      </button>
      <button
        v-if="!installed && !demo"
        class="manager"
        data-testid="core-manage"
        :disabled="!!core.task"
        @click="enter"
      >
        <Layers />版本管理
        <span v-if="core.updateAvailable" class="update">可更新至 {{ core.updateAvailable }}</span>
        <span v-else>{{ core.task === 'change' ? '正在切换…' : '检查更新 · 切换 · 自定义' }}</span>
        <ChevronRight />
      </button>
      <button
        v-if="core.state !== 'missing' || installed"
        class="wide"
        :class="core.needed ? 'outline' : 'primary'"
        data-testid="core-done"
        :disabled="!!core.task"
        @click="$emit('back')"
      >
        {{ fromSettings ? '返回设置' : core.needed ? '返回' : '完成' }}
      </button>
    </template>
  </section>
</template>

<style scoped>
h2,
.runtime,
.file-list,
.manager {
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
  margin-bottom: 14px;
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
  margin: 5px 0 11px;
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
  margin-top: 8px;
  font-size: 12px;
}
p[role='alert'],
.rollback {
  display: flex;
  gap: 6px;
  margin: 10px 0 0;
  align-items: flex-start;
  color: #b43238;
}
.rollback {
  color: #90530b;
  margin: 0 0 8px;
}
p svg {
  margin-top: 2px;
}
.wide {
  margin-top: 14px;
  min-height: 40px;
}
.wide.auto {
  margin-top: 0;
  font-size: 13px;
}
.manager {
  width: 100%;
  margin-top: 12px;
  min-height: 40px;
  gap: 6px;
  font-size: 13px;
}
.manager:hover:enabled {
  color: var(--blue);
}
.manager:disabled {
  opacity: 0.55;
}
.manager span {
  font-size: 12px;
  margin-left: auto;
  color: var(--muted);
}
.manager svg {
  width: 16px;
  color: var(--muted);
}
.manager .update {
  color: var(--blue);
}
@media (max-height: 590px) {
  .wide {
    min-height: 37px;
    margin-top: 10px;
  }
  .runtime {
    padding: 9px 11px;
    margin-bottom: 12px;
  }
  .manager {
    margin-top: 8px;
    min-height: 35px;
  }
  .release-link {
    margin: 5px 0 8px;
  }
  .note {
    margin-top: 6px;
  }
}
</style>
