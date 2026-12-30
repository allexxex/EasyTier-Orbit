<script setup lang="ts">
import { ref, computed, reactive } from 'vue'
import {
  X,
  Plus,
  Trash2,
  Check,
  ShieldCheck,
  Ban,
  Undo2,
  Search,
  ArrowRight,
  MousePointer2,
  UserPlus,
  CircleAlert,
} from '@lucide/vue'
import {
  ui,
  open,
  close,
  save,
  room,
  device,
  pool,
  memberships,
  matches,
  reason,
  assign,
  getDevice,
  nameOf,
  reports,
  logout,
  show,
  byRoom,
  startDrag,
} from './store'
import {
  covers,
  art,
  types,
  roles,
  label,
  stamp,
  symbol,
  localDate,
  cover,
  policies,
  memberStates,
  type Room,
  type Role,
  type Kind,
  type Rule,
  type Port,
} from './model'
import Overlay from './Overlay.vue'
const r = room.value,
  d = device.value
const keepPassword = r?.self_join && !r.code_only
const title = {
  edit: r ? '编辑房间' : '创建房间',
  assign: r ? '添加设备' : '分配房间',
  device: '设备设置',
  block: d?.blocked ? '解除拉黑' : '拉黑设备',
  grant: d?.admin ? '取消管理权限' : '设为管理员设备',
  'reset-admin': '重置管理员初始密码',
  delete: '删除房间',
  remove: '移出房间',
  rule: ui.rule === -1 ? '添加规则' : '修改规则',
  pause: r?.enabled ? '暂停房间' : '启用房间',
  logout: '退出登录',
  delivery: '配置下发状态',
  copy: '复制房间号',
  '': '',
}[ui.modal]
const form = reactive({
  name: r?.name || '',
  type: r?.type || ('game' as Kind),
  cover: r ? cover(r) : covers[ui.rooms.length % 4],
  max_members: r?.max_members || 8,
  expires: localDate(r?.expires_at || null),
  join: r?.self_join || false,
  codeOnly: !!r?.code_only,
  password: '',
  services: (r?.services || []).map((s) => ({ ...s })) as Port[],
})
const note = ref(d?.note || ''),
  q = ref(''),
  scope = ref('全部')
const rule = reactive<Rule>(
  r?.rules[ui.rule]
    ? { ...r.rules[ui.rule] }
    : {
        source_id: r?.members[0]?.device_id || '',
        target_id: r?.members[1]?.device_id || '',
        protocol: 'tcp',
        port: 25565,
        action: 'deny',
      }
)
const chosen = ref(''),
  role = ref<Role>('member')
const choices = computed(() =>
  room.value
    ? pool.value.filter((device) => !reason(room.value!, device) && matches(device, q.value))
    : device.value
      ? ui.rooms.filter(
          (room) =>
            !reason(room, device.value!) && room.name.toLowerCase().includes(q.value.trim().toLowerCase())
        )
      : []
)
const pickedDevice = computed(() => device.value || getDevice(chosen.value))
const pickedRoom = computed(() => room.value || byRoom(chosen.value))
function pick(id: string) {
  chosen.value = id
  if (pickedDevice.value?.admin && role.value === 'observer') role.value = 'member'
}
function toggleJoin() {
  form.join = !form.join
  form.codeOnly = false
  form.password = ''
}
function saveRoom() {
  if (r && (r.self_join !== room.value?.self_join || r.code_only !== room.value?.code_only)) {
    ui.error = '房间加入方式已变化，请重新打开后再编辑。'
    return
  }
  const admin = form.type === 'admin'
  const codeOnly = !admin && form.join && form.codeOnly
  const password = admin || codeOnly ? undefined : form.join ? form.password || undefined : r?.self_join ? '' : undefined
  const len = new TextEncoder().encode(password || '').length
  if (!admin && form.join && !codeOnly && !keepPassword && !password) {
    ui.error = '请设置房间密码，或选择仅凭房间号加入。'
    return
  }
  if (password && (!password.trim() || len < 6 || len > 72)) {
    ui.error = '房间密码需为 6 到 72 字节，且不能全为空格'
    return
  }
  const services = admin ? [] : form.services
  if (new Set(services.map((s) => s.protocol + s.port)).size !== services.length) {
    ui.error = '请移除重复的服务端口'
    return
  }
  const body = {
    name: form.name.trim(),
    type: form.type,
    max_members: form.max_members,
    cover: form.cover,
    code_only: codeOnly && !r?.code_only ? true : undefined,
    password,
    services,
    expires_at:
      r && localDate(r.expires_at) === form.expires
        ? undefined
        : form.expires
          ? new Date(form.expires).toISOString()
          : null,
  }
  if (!body.name) {
    ui.error = '房间名称不能为空'
    return
  }
  void save(r ? 'rooms/' + r.id : 'rooms', r ? 'PATCH' : 'POST', body, r ? '房间设置已更新' : '房间已创建')
}
function saveRule() {
  if (!room.value || !r) return
  if (JSON.stringify(room.value.rules) !== JSON.stringify(r.rules)) {
    ui.error = '规则已变化，请重新打开'
    return
  }
  const list = r.rules.slice()
  if (rule.source_id === rule.target_id) {
    ui.error = '来源与目标不能是同一设备'
    return
  }
  if (
    list.some(
      (v, i) =>
        i !== ui.rule &&
        v.source_id === rule.source_id &&
        v.target_id === rule.target_id &&
        v.port === rule.port &&
        v.protocol === rule.protocol
    )
  ) {
    ui.error = '相同方向与端口已存在规则，请编辑原规则'
    return
  }
  list[ui.rule < 0 ? list.length : ui.rule] = { ...rule }
  void save('rooms/' + r.id, 'PATCH', { rules: list }, '规则已保存，等待设备同步')
}
function submit() {
  if (ui.busy) return
  ui.error = ''
  if (ui.modal === 'edit') return saveRoom()
  if (ui.modal === 'rule') return saveRule()
  if (ui.modal === 'logout') return logout()
  if (ui.modal === 'assign' && pickedRoom.value && pickedDevice.value)
    return assign(pickedRoom.value, pickedDevice.value, role.value)
  if (d) {
    if (ui.modal === 'device')
      return save('devices/' + d.id, 'PATCH', { note: note.value.trim() }, '设备备注已更新')
    if (ui.modal === 'block')
      return save(
        'devices/' + d.id,
        'PATCH',
        { blocked: !d.blocked },
        d.blocked ? '已解除拉黑' : '设备已拉黑'
      )
    if (ui.modal === 'grant') return save('devices/' + d.id, 'PATCH', { admin: !d.admin }, '管理权限已更新')
    if (ui.modal === 'reset-admin') return save('devices/' + d.id, 'PATCH', { reset_admin_password: true }, '管理员初始密码已重置')
    if (ui.modal === 'remove' && r)
      return save('rooms/' + r.id + '/members/' + d.id, 'DELETE', undefined, '已移出，正在撤销访问权限')
  }
  if (r) {
    if (ui.modal === 'delete')
      return save('rooms/' + r.id, 'DELETE', undefined, '已提交删除，正在清理凭证', () => {
        ui.drawer = ''
      })
    if (ui.modal === 'pause')
      return save('rooms/' + r.id, 'PATCH', { enabled: !r.enabled }, r.enabled ? '已暂停房间' : '已启用房间')
  }
  close()
}
const bucket = (status: string) =>
  status === 'running'
    ? '已运行'
    : ['offline', 'disabled'].includes(status)
      ? '离线或关闭'
      : ['unknown', 'ip_mismatch', 'ip_unassigned', 'network_conflict', 'network_unverified'].includes(status)
        ? '异常或未知'
        : '处理中'
const results = computed(() =>
  reports.value.filter(
    ({ r, m }) =>
      (scope.value === '全部' || bucket(m.status) === scope.value) &&
      (r.name + ' ' + nameOf(m.device_id)).toLowerCase().includes(q.value.trim().toLowerCase())
  )
)
</script>
<template>
  <Overlay :title="title" @dismiss="close">
    <form @submit.prevent="submit" :class="'form-' + ui.modal">
      <div class="row top">
        <h2>{{ title }}</h2>
        <span class="spacer" />
        <button type="button" class="icon" aria-label="关闭" @click="close" :disabled="ui.busy"><X /></button>
      </div>
      <div class="fields stack">
        <template v-if="ui.modal === 'edit'">
          <div>
            房间封面
            <div class="covers">
              <button
                v-for="(pic, i) in covers"
                type="button"
                :aria-label="['森林', '霓虹', '落日', '雪山'][i]"
                :aria-pressed="pic === form.cover"
                @click="form.cover = pic"
              >
                <img :src="art[pic]" alt="" />
                <Check v-if="pic === form.cover" />
              </button>
            </div>
          </div>
          <label>
            房间名称
            <input
              data-focus
              v-model="form.name"
              required
              maxlength="80"
              placeholder="给房间起个名字"
              autocomplete="off"
            />
          </label>
          <div class="pair">
            <label>
              房间类型
              <select v-model="form.type" :disabled="r?.type === 'admin'">
                <option v-for="(t, k) of types" :value="k" :disabled="k === 'admin' && !!r">{{ t }}</option>
              </select>
            </label>
            <label>
              人数上限
              <input type="number" min="1" max="254" v-model.number="form.max_members" required />
            </label>
          </div>
          <small>{{ policies[form.type] }}</small>
          <small v-if="!r" data-testid="subnet-hint">网页无法检查本机网络。请确认网段池 {{ ui.settings?.subnet_pool }} 与成员的局域网和 VPN 网段不重叠。</small>
          <label>
            到期时间
            <small>留空即永久有效</small>
            <input type="datetime-local" v-model="form.expires" />
          </label>
          <template v-if="form.type !== 'admin'">
            <div class="row">
              <span>允许通过房间号加入</span>
              <span class="spacer" />
              <button
                type="button"
                class="toggle"
                role="switch"
                :aria-checked="form.join"
                aria-label="允许通过房间号加入"
                @click="toggleJoin"
              >
                <i />
              </button>
            </div>
            <template v-if="form.join">
              <select v-model="form.codeOnly" aria-label="加入方式" @change="form.password = ''">
                <option :value="false">房间号和密码</option>
                <option :value="true">仅凭房间号</option>
              </select>
              <small v-if="form.codeOnly">知道房间号的已报到设备可直接加入。请只将房间号分享给可信的人。</small>
              <input
                v-else
                v-model="form.password"
                :required="!keepPassword"
                type="password"
                autocomplete="new-password"
                aria-label="房间密码"
                :placeholder="keepPassword ? '留空保留原密码，输入新密码即可更换' : '房间密码，6 至 72 字节'"
              />
              <small v-if="keepPassword && !form.codeOnly">更换密码后旧密码失效，已加入成员不受影响。</small>
            </template>
            <small v-else>关闭后只能由管理员指派，已加入成员不受影响。</small>
            <div class="row">
              服务端口
              <span class="spacer" />
              <button
                type="button"
                class="link"
                :disabled="form.services.length >= 64"
                @click="form.services.push({ protocol: 'tcp', port: 25565 })"
              >
                <Plus :size="15" />
                添加端口
              </button>
            </div>
            <div v-for="(service, i) in form.services" :key="i" class="row">
              <select v-model="service.protocol" aria-label="服务协议">
                <option value="tcp">TCP</option>
                <option value="udp">UDP</option>
              </select>
              <input
                required
                type="number"
                aria-label="服务端口"
                min="1"
                max="65535"
                v-model.number="service.port"
              />
              <button class="icon" title="移除端口" type="button" @click="form.services.splice(i, 1)">
                <Trash2 />
              </button>
            </div>
            <small>未指定时，普通房主向玩家开放全部端口，管理员设备默认不开放端口。</small>
          </template>
        </template>
        <template v-else-if="ui.modal === 'assign'">
          <div class="row">
            <UserPlus class="accent" :size="17" />
            {{ r ? '加入 ' + r.name : '为 ' + nameOf(ui.did) + ' 选择房间' }}
          </div>
          <label class="search">
            <Search />
            <input
              data-focus
              v-model="q"
              @input="chosen = ''"
              :placeholder="r ? '搜索可分配的设备' : '搜索可用房间'"
            />
          </label>
          <div class="picker">
            <button
              v-for="it in choices"
              type="button"
              :key="it.id"
              :class="{ picked: chosen === it.id }"
              @click="pick(it.id)"
              :draggable="!!r"
              @dragstart="r && startDrag($event, it.id)"
              @dragend="ui.drag = ui.drop = ''"
            >
              <template v-if="'hostname' in it">
                <component :is="symbol(it)" />
                <span class="truncate">{{ label(it) }}</span>
                <small>{{ it.online ? '在线' : '离线' }}</small>
              </template>
              <template v-else>
                <img :src="art[cover(it)]" alt="" />
                {{ it.name }}
                <small>{{ it.members.length }} / {{ it.max_members }}</small>
              </template>
              <Check v-if="chosen === it.id" class="accent" />
            </button>
          </div>
          <small v-if="!choices.length">没有可选项。已加入、权限不符、已满或未启用的房间不可分配。</small>
          <label>
            成员角色
            <select v-model="role">
              <option v-for="(v, k) of roles" :value="k" :disabled="k === 'observer' && pickedDevice?.admin">
                {{ v }}
              </option>
            </select>
          </label>
          <div
            class="assign-zone"
            v-if="room && choices.length"
            @dragover.prevent="ui.drop = ui.rid"
            @dragleave="ui.drop = ''"
            :class="{ highlight: ui.drop === ui.rid }"
            @drop.prevent="
              () => {
                if (!ui.drag) return
                pick(ui.drag)
                ui.drag = ''
                ui.drop = ''
                submit()
              }
            "
          >
            <MousePointer2 :size="15" />
            也可将设备拖到此处添加
          </div>
        </template>
        <template v-else-if="ui.modal === 'device' && d">
          <h3>{{ d.hostname }}</h3>
          <small>
            {{ d.platform }} · {{ d.online ? '在线' : '离线' }} · 最近在线 {{ stamp(d.last_seen) }}
          </small>
          <label>
            设备备注
            <input data-focus v-model="note" maxlength="100" :placeholder="d.hostname" />
          </label>
          <div class="row flow">
            所属房间
            <button type="button" class="chip" v-for="it of memberships(d.id)" @click="show(it.id)">
              {{ it.name }}
            </button>
            <small v-if="!memberships(d.id).length">暂无</small>
          </div>
          <div class="row flow">
            <button v-if="!d.blocked" type="button" class="btn" @click="open('assign', '', d.id)">
              <Plus />
              分配房间
            </button>
            <button v-if="!d.blocked && ui.owner" type="button" class="btn" @click="open('grant', '', d.id)">
              <ShieldCheck />
              {{ d.admin ? '取消管理员' : '设为管理员' }}
            </button>
            <button v-if="d.admin && !d.blocked && ui.owner" type="button" class="btn" @click="open('reset-admin', '', d.id)">
              <ShieldCheck />{{ d.admin_credential_state === 'uninitialized' ? '生成独立初始密码' : '重置管理员密码' }}
            </button>
            <button v-if="!d.admin || ui.owner" class="btn danger" type="button" @click="open('block', '', d.id)">
              <component :is="d.blocked ? Undo2 : Ban" />
              {{ d.blocked ? '解除拉黑' : '拉黑' }}
            </button>
          </div>
        </template>
        <template v-else-if="ui.modal === 'rule' && r">
          <div class="row">
            <label>
              来源设备
              <select v-model="rule.source_id" required>
                <option v-for="m of r.members" :value="m.device_id">{{ nameOf(m.device_id) }}</option>
              </select>
            </label>
            <ArrowRight />
            <label>
              目标设备
              <select v-model="rule.target_id" required>
                <option v-for="m of r.members" :value="m.device_id">{{ nameOf(m.device_id) }}</option>
              </select>
            </label>
          </div>
          <div class="pair">
            <label>
              协议
              <select v-model="rule.protocol">
                <option value="tcp">TCP</option>
                <option value="udp">UDP</option>
              </select>
            </label>
            <label>
              目标端口
              <input v-model.number="rule.port" required min="1" max="65535" type="number" />
            </label>
          </div>
          <label>
            对该连接
            <select v-model="rule.action">
              <option value="deny">拒绝</option>
              <option v-if="r.type !== 'admin'" value="allow">放行</option>
            </select>
          </label>
          <small>仅作用于从来源设备到目标设备的连接。观察者不可加入放行规则。</small>
        </template>
        <template v-else-if="ui.modal === 'delivery'">
          <small>按设备实际运行状态汇总。运行中代表实例已启动且虚拟 IP 匹配，游戏连通性需另行验证。</small>
          <div
            v-for="rr of ui.rooms.filter((x) => x.issuer === 'retrying' || x.pending_revocations)"
            class="row"
            :class="{ danger: rr.issuer === 'retrying' }"
          >
            <CircleAlert :size="16" />
            {{ rr.name }} {{ rr.issuer === 'retrying' ? '配置同步失败，正在重试' : '' }}
            {{ rr.pending_revocations ? rr.pending_revocations + ' 项撤销中' : '' }}
          </div>
          <div class="row">
            <label class="search">
              <Search />
              <input v-model="q" placeholder="搜索房间或设备" />
            </label>
            <select v-model="scope" aria-label="下发状态">
              <option v-for="s of ['全部', '已运行', '处理中', '异常或未知', '离线或关闭']">{{ s }}</option>
            </select>
          </div>
          <div class="picker">
            <button type="button" v-for="{ r: rr, m } of results" @click="show(rr.id)">
              <span class="truncate">{{ nameOf(m.device_id) }}</span>
              <small>{{ rr.name }}</small>
              <span class="spacer" />
              <span
                :class="m.status === 'running' ? 'accent' : bucket(m.status) === '异常或未知' ? 'danger' : ''"
              >
                {{ memberStates[m.status] || m.status }}
              </span>
            </button>
            <div v-if="!results.length" class="empty">暂无匹配的设备</div>
          </div>
        </template>
        <label v-else-if="ui.modal === 'copy'">
          请选中后复制
          <input
            data-focus
            readonly
            @focus="($event.target as HTMLInputElement).select()"
            :value="ui.copyText"
          />
        </label>
        <p v-else-if="ui.modal === 'grant' && d">
          {{ label(d) }}
          {{
            d.admin
              ? '将失去管理权限并退出所有管理房。'
              : '将可访问普通成员的服务，并可加入管理房。请仅授权可信设备。'
          }}
        </p>
        <p v-else-if="ui.modal === 'remove' && r && d">
          将 {{ label(d) }} 移出「{{ r.name }}」并禁止其自助重入。管理员可以重新指派。
        </p>
        <p v-else-if="ui.modal === 'block' && d">
          {{ label(d) }}
          {{
            d.blocked ? '解除拉黑后需要重新分配房间。' : '将退出所有房间并失去管理权限，解除后不会自动恢复。'
          }}
        </p>
        <p v-else-if="ui.modal === 'pause' && r">
          {{
            r.enabled ? '暂停后将断开所有连接，保留成员与配置。' : '启用后将为已开启连接的成员重新下发配置。'
          }}
        </p>
        <p v-else-if="ui.modal === 'delete' && r">
          将永久删除「{{ r.name }}」，移除全部成员并撤销访问权限。此操作不可恢复。
        </p>
        <p v-else-if="ui.modal === 'logout'">将结束当前浏览器中的管理员会话。</p>
      </div>
      <div v-if="ui.error" class="form-error" role="alert">{{ ui.error }}</div>
      <div class="row bottom" v-if="!['delivery', 'copy'].includes(ui.modal)">
        <button type="button" class="btn" :disabled="ui.busy" @click="close">取消</button>
        <button
          class="btn"
          :class="
            ['delete', 'remove'].includes(ui.modal) || (ui.modal === 'block' && !d?.blocked)
              ? 'destructive'
              : 'primary'
          "
          :disabled="ui.busy || (ui.modal === 'assign' && !chosen)"
        >
          {{
            ui.busy
              ? '提交中…'
              : ui.modal === 'edit' && !r
                ? '创建房间'
                : ui.modal === 'assign'
                  ? '确认分配'
                  : ['edit', 'device', 'rule'].includes(ui.modal)
                    ? '保存更改'
                    : '确认' + title
          }}
        </button>
      </div>
    </form>
  </Overlay>
</template>
