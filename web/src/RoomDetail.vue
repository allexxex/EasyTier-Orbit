<script setup lang="ts">
import { ref, computed } from 'vue'
import {
  X,
  UsersRound,
  SlidersHorizontal,
  Plus,
  Pencil,
  Trash2,
  Copy,
  GripVertical,
  UserMinus,
  ArrowRight,
  Info,
  Network,
  Activity,
  CirclePause,
  CirclePlay,
} from '@lucide/vue'
import { ui, open, save, copy, nameOf, getDevice, notice } from './store'
import {
  art,
  cover,
  types,
  roomState,
  expired,
  active,
  memberStates,
  roles,
  policies,
  stamp,
  type Room,
  type Member,
} from './model'
import Portrait from './Portrait.vue'
import Overlay from './Overlay.vue'
const props = defineProps<{ r: Room }>()
const inviteEntry = ref('')
const inviteOpen = ref(false)
const inviteURL = computed(() => {
  const raw = inviteEntry.value.trim()
  if (!/^https:\/\/[^/?#\\@\s%]+\/?$/i.test(raw) || /:\/?$/.test(raw) || !/^[A-Z0-9]{6}$/i.test(props.r.room_code || '')) return ''
  try {
    const url = new URL(raw)
    if (url.port === '0' || url.origin.length > 1024 || url.hostname.endsWith('.') ||
        url.origin === location.origin.replace(/\.(?=:\d+$|$)/, '')) return ''
    return url.origin + '/invite#' + props.r.room_code
  } catch { return '' }
})
async function share() {
  if (!inviteURL.value) return
  try {
    await navigator.clipboard.writeText(inviteURL.value)
    notice('已复制邀请链接，未包含密码')
  } catch {
    notice('请选中下方邀请链接手动复制',true)
  }
}
const moving = ref(''),
  over = ref(false)
const stats = computed(() => [
  ['运行中', active(props.r)],
  ['待处理', props.r.members.filter((m) => ['waiting', 'stopping', 'issuing'].includes(m.status)).length],
  ['异常', props.r.members.filter((m) => ['unknown', 'ip_mismatch'].includes(m.status)).length],
])
function change(m: Member, e: Event) {
  const el = e.target as HTMLSelectElement
  const role = el.value
  el.value = m.role
  void save('rooms/' + props.r.id + '/members/' + m.device_id, 'PUT', { role }, '角色已更新，等待设备同步')
}
function drag(e: DragEvent, id: string) {
  moving.value = id
  e.dataTransfer?.setData('text/plain', id)
}
function remove() {
  if (moving.value) open('remove', props.r.id, moving.value)
  moving.value = ''
  over.value = false
}
async function deleteRule(index: number) {
  await save(
    'rooms/' + props.r.id,
    'PATCH',
    { rules: props.r.rules.filter((_, i) => index !== i) },
    '例外规则已删除'
  )
}
</script>
<template>
  <Overlay side :inactive="!!ui.modal" :title="r.name" @dismiss="ui.drawer = ''">
    <div class="hero">
      <img :src="art[cover(r)]" alt="" />
      <button class="kebab" aria-label="关闭详情" @click="ui.drawer = ''"><X /></button>
      <div>
        <span class="type" :class="r.type">{{ types[r.type] }}</span>
        <h1>{{ r.name }}</h1>
      </div>
    </div>
    <div class="pad stack">
      <div class="row flow">
        <span :class="roomState(r) === '运行中' ? 'accent' : ''">{{ roomState(r) }}</span>
        <button class="row" v-if="r.room_code" @click="copy(r.room_code)">
          # {{ r.room_code }}
          <Copy :size="14" />
        </button>
        <span class="row mono">
          <Network :size="15" />
          {{ r.subnet }}
        </span>
        <span class="spacer" />
        <button class="btn" @click="open('edit', r.id)" :disabled="r.deleting">
          <Pencil />
          编辑房间
        </button>
      </div>
      <p>
        {{ !r.self_join ? '仅管理员分配' : r.code_only ? '仅凭房间号加入' : '房间号和密码加入' }} ·
        {{ r.expires_at ? stamp(r.expires_at) + ' 到期' : '长期有效' }} · {{ r.members.length }} /
        {{ r.max_members }} 名成员
      </p>
      <div v-if="r.self_join && r.room_code && r.type !== 'admin' && r.enabled && !r.deleting && !expired(r)" class="stack">
        <div class="row">
          <button class="btn" data-testid="invite-share" @click="inviteOpen = !inviteOpen"><Copy />邀请链接</button>
          <small>只分享设备接入地址与房间号</small>
        </div>
        <template v-if="inviteOpen">
          <input v-model="inviteEntry" aria-label="邀请使用的设备接入地址" placeholder="HTTPS 设备接入地址，不能填管理地址" autocomplete="off" />
          <small v-if="inviteEntry && !inviteURL">请填写独立的 HTTPS 设备接入地址。</small>
          <div v-if="inviteURL" class="row">
            <input :value="inviteURL" readonly aria-label="邀请链接" @focus="($event.target as HTMLInputElement).select()" />
            <button class="btn" data-testid="copy-invite" @click="share">复制链接</button>
          </div>
        </template>
      </div>
      <div class="summary row flow">
        <Activity :size="18" />
        <b>配置下发</b>
        <span v-for="s in stats">
          {{ s[0] }}
          <strong>{{ s[1] }}</strong>
        </span>
        <span v-if="r.pending_revocations">{{ r.pending_revocations }} 项撤销中</span>
        <button class="link" @click="open('delivery')">全部结果</button>
      </div>
      <p v-if="r.issuer === 'retrying'" class="danger">
        房间配置同步失败，正在重试。请检查签发器、中继及网络名配置。
      </p>
      <div class="tabs">
        <button :class="{ chosen: ui.tab === 'members' }" @click="ui.tab = 'members'">
          <UsersRound />
          房间成员 {{ r.members.length }}
        </button>
        <button :class="{ chosen: ui.tab === 'rules' }" @click="ui.tab = 'rules'">
          <SlidersHorizontal />
          访问规则 {{ r.rules.length }}
        </button>
      </div>
      <template v-if="ui.tab === 'members'">
        <div class="row flow">
          <small>观察者双向隔离。可将成员拖至下方移除区。</small>
          <span class="spacer" />
          <button class="btn primary" :disabled="r.deleting" @click="open('assign', r.id)">
            <Plus />
            添加设备
          </button>
        </div>
        <div class="member-list">
          <div class="member headings">
            <span>设备</span>
            <span>虚拟 IP</span>
            <span title="该设备到直连节点的最低平均往返延迟，节点可能是中继。">链路延迟</span>
            <span>下发状态</span>
            <span>角色</span>
            <span />
          </div>
          <div
            class="member"
            v-for="m in r.members"
            :key="m.device_id"
            :draggable="!r.deleting"
            @dragstart="drag($event, m.device_id)"
            @dragend="
              () => {
                moving = ''
                over = false
              }
            "
          >
            <button class="identity" @click="open('device', '', m.device_id)" :title="nameOf(m.device_id)">
              <GripVertical :size="15" />
              <Portrait :id="m.device_id" />
              <span class="truncate">
                {{ nameOf(m.device_id) }}
                <small>
                  {{ getDevice(m.device_id)?.online ? '在线' : '离线' }} ·
                  {{ m.joined_via === 'code' ? '自助' : '分配' }}
                </small>
              </span>
            </button>
            <span class="mono">{{ m.virtual_ip }}</span>
            <span>
              {{ m.latency_ms == null ? '—' : m.latency_ms < 1 ? '<1 ms' : Math.round(m.latency_ms) + ' ms' }}
            </span>
            <span
              :class="
                m.status === 'running'
                  ? 'accent'
                  : ['unknown', 'ip_mismatch'].includes(m.status)
                    ? 'danger'
                    : ''
              "
            >
              {{ memberStates[m.status] || m.status }}
            </span>
            <select
              :value="m.role"
              :disabled="ui.busy || r.deleting || !r.enabled"
              @change="change(m, $event)"
              :aria-label="nameOf(m.device_id) + ' 角色'"
            >
              <option
                v-for="(v, k) in roles"
                :value="k"
                :disabled="k === 'observer' && getDevice(m.device_id)?.admin"
              >
                {{ v }}
              </option>
            </select>
            <button
              class="icon"
              :disabled="r.deleting"
              @click="open('remove', r.id, m.device_id)"
              :aria-label="'移除 ' + nameOf(m.device_id)"
            >
              <UserMinus />
            </button>
          </div>
        </div>
        <div
          v-if="r.members.length"
          class="remove-zone"
          :class="{ over }"
          @dragover.prevent="over = !!moving"
          @dragleave="over = false"
          @drop.prevent="remove"
        >
          <UserMinus :size="17" />
          拖到这里移出房间
        </div>
        <p v-else class="empty">房间里还没有设备</p>
        <small class="fine">
          <Info :size="15" />
          链路延迟取设备到直连节点的最低平均往返时间，可能包含中继。无数据时显示 —。
        </small>
      </template>
      <template v-else>
        <h3>基础策略</h3>
        <p>{{ policies[r.type] }} {{ r.type !== 'admin' ? '管理员设备仅向普通玩家开放指定端口。' : '' }}</p>
        <div class="row flow" v-if="r.type !== 'admin'">
          <span class="chip" v-for="s in r.services">{{ s.protocol.toUpperCase() }} · {{ s.port }}</span>
          <small v-if="!r.services.length">未指定服务端口</small>
          <button class="link" @click="open('edit', r.id)">编辑端口</button>
        </div>
        <div class="row">
          <h3>例外规则</h3>
          <span class="spacer" />
          <button
            class="btn primary"
            :disabled="r.members.length < 2 || r.deleting"
            @click="open('rule', r.id)"
          >
            <Plus />
            添加规则
          </button>
        </div>
        <p>
          {{
            r.members.length < 2
              ? '至少分配两台设备后可设置。'
              : '单向生效，优先于基础策略。观察者始终双向隔离。'
          }}
        </p>
        <div v-for="(rule, i) of r.rules" :key="i" class="rule row flow">
          <span class="truncate">{{ nameOf(rule.source_id) }}</span>
          <ArrowRight :size="15" />
          <span class="truncate">{{ nameOf(rule.target_id) }}</span>
          <span class="chip">{{ rule.protocol.toUpperCase() }} · {{ rule.port }}</span>
          <b :class="rule.action === 'allow' ? 'accent' : 'danger'">
            {{ rule.action === 'allow' ? '放行' : '拒绝' }}
          </b>
          <span class="spacer" />
          <button class="icon" title="修改规则" @click="open('rule', r.id, '', i)"><Pencil /></button>
          <button class="icon" title="删除规则" :disabled="ui.busy" @click="deleteRule(i)"><Trash2 /></button>
        </div>
        <div class="empty" v-if="!r.rules.length">暂无例外规则</div>
      </template>
      <div class="row end-line">
        <button class="btn" @click="open('pause', r.id)" :disabled="r.deleting">
          <component :is="r.enabled ? CirclePause : CirclePlay" />
          {{ r.enabled ? '暂停' : '启用' }}房间
        </button>
        <span class="spacer" />
        <button class="btn danger" :disabled="r.deleting" @click="open('delete', r.id)">
          <Trash2 />
          删除房间
        </button>
      </div>
    </div>
  </Overlay>
</template>
