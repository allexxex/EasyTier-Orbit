<script setup lang="ts">
import { computed, onBeforeUnmount, ref } from 'vue'
import {
  ArrowLeft,
  Check,
  CircleAlert,
  Cpu,
  Download,
  FolderOpen,
  History,
  LoaderCircle,
  RefreshCw,
  ShieldAlert,
  Trash2,
} from '@lucide/vue'
import type { Change, Kernel, Release, useCore } from './core'

const props = defineProps<{
  core: ReturnType<typeof useCore>
  connected: boolean
}>()
defineEmits<{ back: [] }>()
type Choice = {
  action: Change
  id: string
  title: string
  custom: boolean
  digest?: string
}
const pending = ref<Choice>()
const trust = ref(false)
const catalogPage = ref(false)
const changed = ref('')
const files = ['easytier-core.exe', 'Packet.dll', 'wintun.dll']
const actions = {
  download: '下载并切换',
  select: '切换内核',
  rollback: '回退内核',
  import: '导入并切换',
  remove: '移除内核',
}
const local = computed(() => props.core.installed)
const active = computed(() => props.core.active)
const previous = computed(() => props.core.previous)
const locked = computed(() => props.connected || props.core.busy)
const progress = computed(() => props.core.task === 'change')
const short = (digest: string) => digest.slice(0, 10)
const size = (bytes: number) => (bytes / 1048576).toFixed(1) + ' MiB'
const title = (k: Kernel) => (k.custom ? '自定义 · ' + short(k.digest) : 'EasyTier ' + k.version)
const remote = computed(() => props.core.catalog)
let disposed = false
let selectedFrom = ''
let priorId = ''

function choose(choice: Choice) {
  if (disposed || locked.value) return
  props.core.error = ''
  changed.value = ''
  trust.value = false
  selectedFrom = active.value?.id ?? ''
  priorId = previous.value?.id ?? ''
  pending.value = choice
}
function select(k: Kernel, rollback = false) {
  if (k.id === active.value?.id) return
  choose({
    action: rollback ? 'rollback' : 'select',
    id: k.id,
    title: title(k),
    custom: k.custom,
    digest: k.digest,
  })
}
function remove(k: Kernel) {
  if (!props.core.canRemove(k)) return
  choose({
    action: 'remove',
    id: k.id,
    title: title(k),
    custom: false,
    digest: k.digest,
  })
}
function download(r: Release) {
  if (!r.compatible || props.core.onDisk(r.version)) return
  choose({
    action: 'download',
    id: r.version,
    title: 'EasyTier ' + r.version + ' · ' + size(r.size),
    custom: false,
    digest: r.digest,
  })
}
async function custom() {
  if (locked.value) return
  changed.value = ''
  await props.core.pickCustom()
  const preview = props.core.preview
  if (!preview || disposed) return
  if (locked.value) return props.core.cancelPreview()
  choose({
    action: 'import',
    id: preview.id,
    title: '自定义内核',
    custom: true,
  })
}
function cancel() {
  if (progress.value) return
  trust.value = false
  pending.value = undefined
  void props.core.cancelPreview()
}
onBeforeUnmount(() => {
  disposed = true
  void props.core.cancelPreview()
})
async function confirm() {
  const item = pending.value
  if (!item || locked.value || (item.custom && !trust.value)) return
  if (
    (active.value?.id ?? '') !== selectedFrom ||
    (item.action === 'rollback' && (previous.value?.id ?? '') !== priorId) ||
    (item.action === 'download' &&
      (props.core.onDisk(item.id) ||
        !remote.value?.some(
          (r) => r.version === item.id && r.digest === item.digest && r.compatible,
        ))) ||
    (['select', 'remove', 'rollback'].includes(item.action) &&
      !local.value.some(
        (k) =>
          k.id === item.id &&
          k.digest === item.digest &&
          (item.action !== 'remove' || props.core.canRemove(k)),
      ))
  ) {
    cancel()
    props.core.error = '版本信息已变化，请重新选择并确认。'
    return
  }
  const ok = await props.core.change(item.action, item.id)
  pending.value = undefined
  trust.value = false
  catalogPage.value = false
  if (ok && item.action === 'remove') {
    changed.value = '已移除 ' + item.title + '。'
  } else if (ok && !props.core.lastRollback && props.core.active) {
    changed.value = '已切换至 ' + title(props.core.active) + '。'
  }
}
</script>

<template>
  <section data-testid="core-versions">
    <h2>
      <button
        class="icon-btn"
        :disabled="progress"
        :aria-label="pending ? '返回版本管理' : '返回内核设置'"
        @click="pending ? cancel() : $emit('back')"
      >
        <ArrowLeft />
      </button>
      {{ pending ? actions[pending.action] : '内核版本' }}
    </h2>
    <p v-if="connected" class="notice" data-testid="core-in-use" role="status">
      <CircleAlert />请先断开所有服务器，再切换或导入内核。
    </p>
    <template v-if="pending">
      <div class="review">
        <ShieldAlert v-if="pending.custom" /><Cpu v-else />
        <div>
          <strong>{{ pending.title }}</strong>
          <p>{{ active ? '当前使用 ' + title(active) : 'Windows x86_64' }}</p>
        </div>
      </div>
      <p class="risk" v-if="pending.custom">
        自定义程序未经官方验证，会以当前用户权限运行，连接时可读取网络配置。恶意文件可能控制电脑或泄露信息。
      </p>
      <p class="explain" v-if="pending.action === 'remove'">
        将从 Orbit 的内核缓存中移除此版本，保留原始导入文件。此操作无法撤销。
      </p>
      <p class="explain" v-else>
        确认后将用 <code>--version</code> 试运行内核。{{
          active ? '若试运行失败，将保留当前版本。' : '通过检查后才会启用。'
        }}
      </p>
      <div
        v-if="pending.action === 'import' && core.preview"
        class="hashes"
        data-testid="core-hashes"
      >
        <div v-for="(sum, i) in core.preview.hashes" :key="files[i]">
          <small>{{ files[i] }} · SHA-256</small><code>{{ sum }}</code>
        </div>
      </div>
      <div v-else-if="pending.digest" class="hashes">
        <small>{{ pending.action === 'download' ? '官方 ZIP' : '内核' }} · SHA-256</small>
        <code>{{ pending.digest }}</code>
      </div>
      <label class="trust" v-if="pending.custom">
        <input type="checkbox" :disabled="progress" data-testid="core-trust" v-model="trust" />
        我已核对来源和摘要，信任并允许运行此程序
      </label>
      <div class="actions">
        <button class="outline" data-testid="core-cancel" :disabled="progress" @click="cancel">
          取消
        </button>
        <button
          class="primary"
          data-testid="core-confirm"
          :disabled="locked || (pending.custom && !trust)"
          @click="confirm"
        >
          <LoaderCircle v-if="progress" class="spin" />{{
            progress
              ? pending.action === 'download'
                ? '正在下载并验证…'
                : pending.action === 'remove'
                  ? '正在移除…'
                  : '正在验证…'
              : '确认' + actions[pending.action]
          }}
        </button>
      </div>
    </template>
    <template v-else>
      <div class="choices">
        <button data-testid="core-local" :aria-pressed="!catalogPage" @click="catalogPage = false">
          已安装 {{ local.length }}
        </button>
        <button data-testid="core-catalog" :aria-pressed="catalogPage" @click="catalogPage = true">
          官方版本<span v-if="core.updateAvailable" class="dot" aria-label="有可用更新"></span>
        </button>
      </div>
      <p v-if="core.error" class="problem" role="alert">{{ core.error }}</p>
      <p v-else-if="core.needsRepair" class="notice" role="status">
        <CircleAlert />内核校验失败。可重新下载官方版本，或选择其他内核。
      </p>
      <p v-else-if="core.lastRollback" class="notice" role="status">
        <History />上次启动异常，已自动回退。
      </p>
      <p v-else-if="changed" class="success" role="status"><Check />{{ changed }}</p>
      <template v-if="!catalogPage">
        <p v-if="!local.length" class="empty">还没有可用内核。可检查官方版本或从本地导入。</p>
        <div v-else class="rows">
          <div class="item" v-for="k in local" :key="k.id" data-testid="core-version">
            <div>
              <strong>{{ title(k) }}</strong>
              <small
                >{{ k.custom ? '自行导入' : '官方版本'
                }}<template v-if="previous?.id === k.id"> · 上一版本</template></small
              >
            </div>
            <span v-if="active?.id === k.id" class="current" data-testid="core-current"
              ><Check />当前</span
            >
            <div v-else class="controls">
              <button
                v-if="core.canRemove(k)"
                class="icon-btn"
                data-testid="core-version-remove"
                :aria-label="'移除 ' + title(k)"
                title="移除缓存"
                :disabled="locked"
                @click="remove(k)"
              >
                <Trash2 />
              </button>
              <button
                class="outline"
                data-testid="core-version-select"
                :disabled="locked"
                @click="select(k)"
              >
                切换
              </button>
            </div>
          </div>
        </div>
        <button
          v-if="previous"
          class="restore"
          data-testid="core-rollback"
          :disabled="locked"
          @click="select(previous, true)"
        >
          <History />回退至 {{ title(previous) }}
        </button>
        <button v-if="core.updateAvailable" class="offer" @click="catalogPage = true">
          <Download />可更新至 {{ core.updateAvailable }}
        </button>
        <button class="outline wide" data-testid="core-custom" :disabled="locked" @click="custom">
          <LoaderCircle v-if="core.task === 'preview'" class="spin" /><FolderOpen v-else />
          {{ core.task === 'preview' ? '正在读取文件摘要…' : '导入自定义内核' }}
        </button>
        <p class="footnote">
          选择含 easytier-core.exe、Packet.dll 和 wintun.dll 的本地文件夹。确认后才会运行程序。
        </p>
      </template>
      <template v-else>
        <div class="check">
          <div>
            <strong>EasyTier 官方发布</strong>
            <small>已签名镜像（若配置）或 GitHub · Windows x86_64</small>
          </div>
          <button
            class="outline"
            data-testid="core-check-versions"
            :disabled="core.busy"
            @click="core.checkVersions"
          >
            <RefreshCw :class="{ spin: core.checking }" />{{
              core.checking ? '检查中…' : '检查更新'
            }}
          </button>
        </div>
        <p v-if="core.catalogError" role="alert" class="problem">
          {{ core.catalogError }}
        </p>
        <p v-else-if="!remote" class="empty">
          点击检查更新获取正式版列表。下载和切换都需要你确认。
        </p>
        <p v-else-if="!remote.length" class="empty">未找到 Windows x64 正式版。</p>
        <div v-else class="rows">
          <div class="item" v-for="r in remote" :key="r.version" data-testid="core-release-row">
            <div>
              <strong>{{ r.version }}</strong
              ><span v-if="r.version === core.updateAvailable" class="tag">可更新</span>
              <small>{{ size(r.size) }} · SHA-256 {{ short(r.digest) }}</small>
            </div>
            <span class="current" v-if="core.onDisk(r.version)">{{
              core.version === r.version ? '当前版本' : '已安装'
            }}</span>
            <span v-else-if="!r.compatible" class="unsupported">暂不支持</span>
            <button
              v-else
              class="outline"
              data-testid="core-version-download"
              :disabled="locked"
              @click="download(r)"
            >
              <Download />{{ core.cached(r.version) ? '重新下载' : '下载' }}
            </button>
          </div>
        </div>
        <div class="automatic">
          <div>
            <strong>自动检查内核更新</strong>
            <small>每 24 小时检查一次，默认只提示。</small>
          </div>
          <button
            class="switch"
            role="switch"
            :aria-checked="core.automatic"
            aria-label="自动检查内核更新"
            :disabled="core.busy"
            data-testid="core-auto"
            @click="core.toggleAuto"
          >
            <i />
          </button>
        </div>
        <div class="automatic">
          <div><strong>自动更新内核</strong><small>断开全部连接后切换到已验证的官方稳定版。关闭后，软件升级仍会更新随包内核。</small></div>
          <button class="switch" role="switch" :aria-checked="core.autoApply" aria-label="自动更新内核" :disabled="core.busy" data-testid="core-auto-apply" @click="core.toggleAutoApply"><i /></button>
        </div>
      </template>
    </template>
  </section>
</template>

<style scoped>
:global(dialog:has([data-testid='core-versions'])) {
  width: 462px;
}
h2,
.notice,
.review,
.actions,
.item,
.controls,
.current,
.check,
.automatic,
.success {
  display: flex;
  align-items: center;
  gap: 10px;
}
h2 .icon-btn {
  margin-left: -6px;
}
p {
  font-size: 13px;
}
small {
  display: block;
  line-height: 1.55;
  font-size: 12px;
  margin-top: 3px;
}
.notice,
.success,
.problem,
.risk {
  font-size: 13px;
  border-radius: 9px;
  padding: 10px 12px;
  margin-bottom: 12px;
}
.notice,
.risk {
  color: #82501c;
  background: #fff7e8;
}
.success {
  color: #087553;
  background: #e7f8f1;
}
.problem {
  color: #aa3437;
  background: #fff2f2;
}
button:disabled:not(.primary) {
  opacity: 0.48;
}
.choices {
  display: flex;
  gap: 4px;
  padding: 4px;
  background: var(--light);
  border-radius: 10px;
  margin-bottom: 10px;
}
.choices button {
  flex: 1;
  height: 32px;
  font-weight: 500;
  font-size: 13px;
  color: #57677d;
}
.choices button[aria-pressed='true'] {
  box-shadow: 0 1px 4px #22345a13;
  color: var(--blue);
  background: #fff;
}
.choices .dot {
  position: static;
  width: 6px;
  height: 6px;
  background: var(--blue);
  border-radius: 50%;
}
.rows {
  max-height: clamp(127px, 30dvh, 274px);
  overflow: auto;
  overscroll-behavior: contain;
  padding: 0 5px;
}
.item,
.check,
.automatic {
  justify-content: space-between;
  min-height: 62px;
  padding: 10px 0;
}
.item + .item,
.automatic {
  border-top: 1px solid var(--hair);
}
.check {
  margin: 0 5px 5px;
  border-bottom: 1px solid var(--hair);
}
.item strong,
.check strong,
.automatic strong {
  font-size: 14px;
  font-weight: 500;
}
.item .outline,
.check .outline {
  padding: 0 11px;
  min-height: 32px;
  font-size: 13px;
}
.current,
.unsupported,
.tag {
  font-size: 12px;
  font-weight: 500;
  gap: 4px;
  color: #087553;
}
.unsupported {
  color: var(--muted);
}
.tag {
  color: var(--blue);
  margin-left: 8px;
}
.item svg,
.check svg,
.restore svg,
.offer svg {
  height: 15px;
  width: 15px;
}
.restore,
.offer {
  display: flex;
  font-size: 13px;
  color: var(--blue);
  min-height: 34px;
  margin: 5px 5px 0;
}
.restore:enabled:hover,
.offer:hover {
  color: var(--dark);
}
.wide {
  min-height: 39px;
  margin-top: 14px;
}
.footnote {
  font-size: 12px;
  margin-top: 8px;
}
.empty {
  margin: 20px 5px;
  line-height: 1.7;
}
.automatic {
  margin: 8px 5px 0;
  padding-bottom: 0;
}
.review {
  background: var(--light);
  border-radius: 10px;
  padding: 12px 14px;
  margin-bottom: 12px;
}
.review svg {
  width: 22px;
  height: 22px;
  color: var(--blue);
}
.risk,
.explain {
  line-height: 1.55;
  margin-bottom: 10px;
}
.explain {
  color: #5b677a;
}
.hashes {
  background: var(--light);
  padding: 10px 12px;
  border-radius: 10px;
  font-size: 11px;
}
.hashes div + div {
  margin-top: 8px;
}
.hashes small {
  font-size: 12px;
  margin: 0 0 2px;
}
.hashes code {
  display: block;
  font:
    12px/1.4 Consolas,
    monospace;
  user-select: text;
  word-break: break-all;
}
.trust {
  display: flex;
  align-items: center;
  gap: 8px;
  margin: 14px 0 0;
  font-size: 13px;
  cursor: pointer;
  font-weight: 400;
}
.trust input {
  accent-color: var(--blue);
  width: 15px;
  height: 15px;
  flex: none;
  cursor: pointer;
}
.actions {
  margin-top: 16px;
}
.actions .primary {
  flex: 1;
}
.actions .outline {
  min-width: 82px;
}
@media (max-height: 620px) {
  .hashes {
    padding: 8px 10px;
  }
  .hashes div + div {
    margin-top: 4px;
  }
  .hashes code {
    font-size: 11px;
  }
  .risk,
  .explain {
    font-size: 12px;
  }
  .review {
    padding: 8px 12px;
  }
  .actions {
    margin-top: 10px;
  }
}
</style>
