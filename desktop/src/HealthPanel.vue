<script setup lang="ts">
import { computed, nextTick, ref } from 'vue'
import { ArrowLeft, ChevronDown, Download, RefreshCw } from '@lucide/vue'
import { demo, message, saveDiagnostics } from './api'
import { formatLatency, statuses, type health } from './health'
import { title, type Server } from './servers'
import LatencyHistory from './LatencyHistory.vue'
import SelfCheck from './SelfCheck.vue'

const props = defineProps<{ diagnostics: ReturnType<typeof health>; recovering?: number; selected:Server; servers:Server[] }>()
defineEmits<{ back: []; refresh: [] }>()
const { observed, service } = props.diagnostics
const mode = computed(() =>
  props.recovering
    ? props.recovering + ' 台恢复中'
    : {
        unknown: demo ? '演示模式' : '状态未知',
        portable: '便携版',
        off: '未启用',
        running: '运行中',
        stopped: '停止或恢复中',
      }[service.value],
)
const syncing = computed(() =>
  observed.value.some(({ server }) => server.syncing || server.pending),
)
const saving = ref(false)
const exported = ref('')
const error = ref('')
const expanded = ref<Server>()
async function toggle(server: Server, event: Event) {
  const row = (event.currentTarget as HTMLElement).parentElement
  expanded.value = expanded.value === server ? undefined : server
  if (expanded.value) {
    await nextTick()
    row?.scrollIntoView({ block: 'nearest' })
  }
}
async function save() {
  if (saving.value) return
  saving.value = true
  exported.value = error.value = ''
  try {
    exported.value = await saveDiagnostics(props.diagnostics.report())
  } catch (e) {
    error.value = message(e)
  } finally {
    saving.value = false
  }
}
</script>
<template>
  <section data-testid="health-page">
    <h2>
      <button aria-label="返回设置" class="icon-btn" @click="$emit('back')"><ArrowLeft /></button
      >网络诊断
    </h2>
    <div class="summary-bar">
      <span>后台服务 · {{ mode }}</span>
      <button
        data-testid="health-refresh"
        class="small"
        :disabled="syncing"
        @click="$emit('refresh')"
      >
        <RefreshCw :class="{ spin: syncing }" />刷新
      </button>
    </div>
    <div v-if="observed.length" class="server-status">
      <article
        v-for="{ server, state, latency_ms, samples, events } of observed"
        :key="server.device || server.admin"
        data-testid="health-row"
      >
        <button
          class="inspect"
          data-testid="health-toggle"
          :aria-expanded="expanded === server"
          title="查看链路延迟与状态变化"
          @click="toggle(server, $event)"
        >
          <span class="line">
            <strong :title="title(server)">{{ title(server) }}</strong>
            <span
              :class="{
                good: state === 'connected',
                warning: !['idle', 'connected', 'pending', 'admin', 'starting'].includes(state),
              }"
              >{{ statuses[state][0] }}</span
            >
            <ChevronDown aria-hidden="true" />
          </span>
          <small>
            <template v-if="latency_ms != null"
              >各房间最佳链路 RTT 的最高值 {{ formatLatency(latency_ms) }}</template
            >
            <template v-if="state !== 'connected'"
              >{{ latency_ms != null ? ' · ' : '' }}{{ statuses[state][1] }}</template
            >
          </small>
        </button>
        <LatencyHistory
          v-if="expanded === server"
          :samples="samples"
          :current="latency_ms"
          :events="events"
        />
      </article>
    </div>
    <p v-else class="empty-status">添加服务器后可查看连接状态。</p>
    <SelfCheck :selected="selected" :servers="servers" />
    <small
      >仅导出本次运行的版本、服务状态、延迟和最近的状态变化。不含服务器名称、地址、密码或房间信息。</small
    >
    <button class="outline wide" data-testid="diagnostics-export" :disabled="saving" @click="save">
      <Download />{{ saving ? '保存中…' : '导出诊断记录' }}
    </button>
    <p role="status" v-if="exported" class="saved">
      {{ demo ? '已生成演示文件' : '已保存到下载目录' }} · {{ exported.split(/[\\/]/).pop() }}
    </p>
    <p role="alert" v-else-if="error">{{ error }}</p>
  </section>
</template>
<style scoped>
h2,
.summary-bar,
.line {
  display: flex;
  align-items: center;
  gap: 10px;
}
h2 button {
  margin-left: -6px;
}
.summary-bar,
.line {
  justify-content: space-between;
}
.summary-bar {
  margin: -4px 0 2px;
  padding: 8px 8px 8px 14px;
  background: var(--light);
  border-radius: 10px;
  font-size: 13px;
}
.summary-bar button {
  min-height: 30px;
  font-size: 13px;
  padding: 0 8px;
  color: var(--blue);
}
.summary-bar svg {
  width: 15px;
}
.server-status {
  max-height: min(36vh, 310px);
  overflow: auto;
  margin: 4px 0 12px;
  scrollbar-width: thin;
}
article {
  border-bottom: 1px solid var(--hair);
}
.inspect {
  display: block;
  width: 100%;
  padding: 10px 2px;
  text-align: left;
}
.inspect:hover strong {
  color: var(--blue);
}
.inspect svg {
  width: 15px;
  height: 15px;
  color: var(--muted);
}
.inspect[aria-expanded='true'] svg {
  transform: rotate(180deg);
}
.line strong {
  margin-right: auto;
  overflow: hidden;
  white-space: nowrap;
  text-overflow: ellipsis;
  font-size: 14px;
  font-weight: 500;
}
.line span {
  flex-shrink: 0;
  font-size: 12px;
  color: var(--muted);
}
.line span.good {
  color: #087553;
}
.line span.warning {
  color: #99520a;
}
small,
.saved {
  font-size: 12px;
  line-height: 1.7;
  margin-top: 4px;
  display: block;
}
.empty-status {
  padding: 26px 0;
  text-align: center;
}
.saved {
  overflow-wrap: anywhere;
  user-select: text;
  color: var(--green);
}
.wide {
  margin-top: 16px;
  min-height: 39px;
}
</style>
