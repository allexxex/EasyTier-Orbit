<script setup lang="ts">
import { nextTick, onMounted, reactive, ref } from 'vue'
import { Plus, Trash2, X } from '@lucide/vue'
import type { AdminRoom, Mutation, Kind, Port } from './types'
import { cover, covers, kinds } from './RoomModel'

const props = defineProps<{
  room?: AdminRoom
  busy: boolean
  mutate: Mutation
  subnetAvoidance: boolean
  failure: string
}>()
const emit = defineEmits<{ close: [] }>()
const modal = ref<HTMLDialogElement>()
const error = ref('')
const original = props.room
const keepPassword = original?.self_join && !original.code_only
function localTime(value: string | null | undefined) {
  if (!value) return ''
  const d = new Date(value)
  return new Date(d.getTime() - d.getTimezoneOffset() * 60000).toISOString().slice(0, 16)
}
const form = reactive({
  name: original?.name || '',
  type: original?.type || ('game' as Kind),
  cover: original ? cover(original) : ('forest' as const),
  max_members: original?.max_members || 8,
  expires: localTime(original?.expires_at),
  join: original?.self_join || false,
  codeOnly: !!original?.code_only,
  password: '',
  services: (original?.services || []).map((s) => ({ ...s })) as Port[],
})
const hints: Record<Kind, string> = {
  game: '普通成员之间可以互访。',
  isolated: '普通成员之间隔离，可以访问房主。',
  admin: '仅可分配管理员设备，管理员设备之间默认互访。',
}
onMounted(() => modal.value?.showModal())
function toggleJoin() {
  form.join = !form.join
  form.codeOnly = false
  form.password = ''
}
function close() {
  if (props.busy) return
  form.password = ''
  emit('close')
}
function fields(r: AdminRoom) {
  return JSON.stringify([r.name, r.type, r.cover, r.max_members, r.expires_at, r.self_join, r.code_only, r.services])
}
async function save() {
  if (props.busy) return
  error.value = ''
  if (original && (!props.room || props.room.deleting || fields(original) !== fields(props.room))) {
    error.value = '房间配置已变化，请关闭后重新编辑。'
    return
  }
  const admin = form.type === 'admin'
  const codeOnly = !admin && form.join && form.codeOnly
  const password = admin || codeOnly
    ? undefined
    : form.join
      ? form.password || undefined
      : original?.self_join
        ? ''
        : undefined
  const length = new TextEncoder().encode(password || '').length
  if (!form.name.trim()) {
    error.value = '请填写房间名称。'
    return
  }
  if (!admin && form.join && !codeOnly && !keepPassword && !password) {
    error.value = '请设置房间密码，或选择仅凭房间号加入。'
    return
  }
  if (password && (!password.trim() || length < 6 || length > 72)) {
    error.value = '房间密码应为 6 至 72 字节，且不能全为空格。'
    return
  }
  const services = admin ? [] : form.services
  if (new Set(services.map((p) => p.protocol + p.port)).size !== services.length) {
    error.value = '同一协议下的端口不能重复。'
    return
  }
  const changed = form.expires !== localTime(original?.expires_at)
  if (changed && form.expires && !(Date.parse(form.expires) > Date.now())) {
    error.value = '到期时间应晚于当前时间。'
    return
  }
  const ok = await props.mutate(original ? 'rooms/' + original.id : 'rooms', original ? 'PATCH' : 'POST', {
    name: form.name.trim(),
    type: form.type,
    cover: form.cover,
    max_members: form.max_members,
    services,
    code_only: codeOnly && !original?.code_only ? true : undefined,
    password,
    expires_at: !changed ? undefined : form.expires ? new Date(form.expires).toISOString() : null,
  })
  form.password = ''
  if (ok) emit('close')
  else {
    await nextTick()
    error.value = props.failure || '保存失败，请检查房间配置或中继资源。'
  }
}
</script>

<template>
  <dialog ref="modal" aria-labelledby="room-editor-title" @cancel.prevent="close">
    <form @submit.prevent="save">
      <div class="heading">
        <h2 id="room-editor-title">{{ original ? '编辑房间' : '创建房间' }}</h2>
        <button type="button" class="icon-btn" aria-label="关闭" :disabled="busy" @click="close">
          <X />
        </button>
      </div>
      <div class="scroll">
        <fieldset :disabled="busy">
          <label
            >房间名称
            <input
              v-model="form.name"
              data-testid="room-name"
              maxlength="80"
              placeholder="输入房间名称"
              required
              autocomplete="off"
              autofocus
            />
          </label>
          <div class="line icons">
            房间图标
            <button
              v-for="(option, key) in covers"
              :key="key"
              type="button"
              :aria-label="option.name"
              :aria-pressed="form.cover === key"
              :class="['tile', key]"
              @click="form.cover = key"
            >
              <component :is="option.icon" />
            </button>
          </div>
          <div class="pair">
            <label
              >房间类型
              <select v-model="form.type" :disabled="original?.type === 'admin'">
                <option
                  v-for="(name, key) in kinds"
                  :key="key"
                  :value="key"
                  :disabled="!!original && key === 'admin'"
                >
                  {{ name }}
                </option>
              </select>
            </label>
            <label
              >人数上限<input
                v-model.number="form.max_members"
                type="number"
                required
                :min="room?.members.length || 1"
                max="254"
            /></label>
          </div>
          <p>{{ hints[form.type] }}</p>
          <p v-if="!original" data-testid="subnet-hint">
            {{ subnetAvoidance
              ? '自动避开此电脑已占用的网段。只向主控发送网段池内需跳过的序号，不更改已有房间。'
              : '当前主控不支持自动避让。请确认网段池与成员的局域网和 VPN 网段不重叠。' }}
          </p>
          <template v-if="form.type !== 'admin'">
            <div class="line divider">
              <span>允许通过房间号加入</span>
              <button
                type="button"
                role="switch"
                aria-label="允许通过房间号加入"
                data-testid="room-join-toggle"
                class="switch"
                :aria-checked="form.join"
                @click="toggleJoin"
              >
                <i />
              </button>
            </div>
            <template v-if="form.join">
              <select v-model="form.codeOnly" aria-label="加入方式" data-testid="room-join-mode" @change="form.password = ''">
                <option :value="false">房间号和密码</option>
                <option :value="true">仅凭房间号</option>
              </select>
              <p v-if="form.codeOnly">知道房间号的已报到设备可直接加入。请只将房间号分享给可信的人。</p>
              <input
                v-else
                v-model="form.password"
                aria-label="房间密码"
                data-testid="room-password"
                :required="!keepPassword"
                autocomplete="new-password"
                type="password"
                :placeholder="keepPassword ? '留空保留原密码' : '房间密码，6 至 72 字节'"
              />
            </template>
            <p v-else>仅管理员可分配设备，已加入的成员不受影响。</p>
          </template>
          <details :open="!!form.expires || form.services.length > 0">
            <summary>{{ form.type === 'admin' ? '到期时间' : '到期时间与服务端口' }}</summary>
            <label
              >到期时间 <small>留空表示长期有效</small>
              <input type="datetime-local" v-model="form.expires" />
            </label>
            <template v-if="form.type !== 'admin'">
              <div class="line">
                服务端口
                <button
                  type="button"
                  class="add"
                  :disabled="form.services.length >= 64"
                  @click="form.services.push({ protocol: 'tcp', port: 25565 })"
                >
                  <Plus />添加端口
                </button>
              </div>
              <p>设置后，普通成员只能通过指定端口访问房主及管理员设备。</p>
              <div v-for="(port, i) in form.services" :key="i" class="port">
                <select aria-label="服务协议" v-model="port.protocol">
                  <option value="tcp">TCP</option>
                  <option value="udp">UDP</option>
                </select>
                <input
                  aria-label="服务端口"
                  v-model.number="port.port"
                  type="number"
                  min="1"
                  max="65535"
                  required
                />
                <button
                  class="icon-btn"
                  type="button"
                  aria-label="删除端口"
                  @click="form.services.splice(i, 1)"
                >
                  <Trash2 />
                </button>
              </div>
            </template>
          </details>
        </fieldset>
      </div>
      <div class="buttons">
        <p v-if="error" role="alert">{{ error }}</p>
        <button type="button" class="outline" @click="close" :disabled="busy">取消</button>
        <button class="primary" :disabled="busy" data-testid="room-save">
          {{ original ? '保存' : '创建房间' }}
        </button>
      </div>
    </form>
  </dialog>
</template>

<style scoped>
dialog {
  width: 490px;
}
form {
  display: flex;
  flex-direction: column;
  max-height: calc(100dvh - 36px);
}
.heading,
.line,
.buttons,
.port {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
}
.heading {
  padding: 21px 22px 12px 28px;
}
.scroll {
  min-height: 0;
  overflow: auto;
}
fieldset {
  padding: 4px 28px 18px;
  border: none;
  margin: 0;
  min-width: 0;
}
.line,
label,
details {
  font-size: 13px;
  font-weight: 500;
  margin-top: 16px;
}
fieldset > label:first-child {
  margin-top: 0;
}
.divider,
details {
  border-top: 1px solid var(--hair);
  padding-top: 16px;
}
.icons {
  justify-content: flex-start;
  gap: 12px;
}
.tile {
  border-radius: 9px;
  width: 34px;
  height: 34px;
}
.tile:first-child {
  margin-left: 4px;
}
.tile svg {
  width: 18px;
  height: 18px;
}
.tile[aria-pressed='true'] {
  outline: 2px solid var(--blue);
  outline-offset: 2px;
}
.pair {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: 14px;
}
input,
select {
  font: inherit;
  color: inherit;
  font-weight: 400;
  font-size: 14px;
  display: block;
  border: 1px solid #d8dee8;
  border-radius: 8px;
  padding: 0 11px;
  height: 38px;
  width: 100%;
  background: white;
  margin-top: 8px;
}
input:focus,
select:focus {
  outline: 0;
  border-color: var(--blue);
  box-shadow: 0 0 0 3px #4960ef13;
}
small,
p {
  font-size: 12px;
  margin-top: 7px;
  font-weight: 400;
}
small {
  margin-left: 6px;
}
summary {
  cursor: pointer;
}
.port select {
  width: 115px;
}
.port button {
  flex: none;
  margin-top: 8px;
}
.add {
  color: var(--blue);
  gap: 4px;
}
svg {
  width: 16px;
}
.buttons {
  justify-content: flex-end;
  border-top: 1px solid var(--hair);
  padding: 15px 28px 20px;
}
.buttons > button {
  flex: none;
}
.buttons p {
  margin: 0 auto 0 0;
  font-size: 12px;
}
</style>
