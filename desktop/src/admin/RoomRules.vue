<script setup lang="ts">
import { nextTick, ref } from 'vue'
import { ArrowRight, Pencil, Plus, Trash2 } from '@lucide/vue'
import type { AdminRoom, Mutation, Rule } from './types'
const props = defineProps<{
  room: AdminRoom
  busy: boolean
  mutate: Mutation
  nameOf: (id: string) => string
}>()
const dialog = ref<HTMLDialogElement>()
const editing = ref<{ index: number; rules: Rule[]; value: Rule; deleting: boolean }>()
const error = ref('')
async function edit(index = -1, deleting = false) {
  const { members, rules } = props.room
  error.value = ''
  editing.value = {
    index,
    deleting,
    rules,
    value: rules[index]
      ? { ...rules[index] }
      : {
          source_id: members[0].device_id,
          target_id: members[1].device_id,
          protocol: 'tcp',
          port: 25565,
          action: 'deny',
        },
  }
  await nextTick()
  dialog.value?.showModal()
}
function close() {
  if (!props.busy) editing.value = undefined
}
async function save() {
  if (!editing.value || props.busy || props.room.deleting) return
  const { rules, value, index, deleting } = editing.value
  const list = rules.slice()
  if (JSON.stringify(props.room.rules) !== JSON.stringify(rules)) {
    error.value = '访问规则已更新，请重新打开。'
    return
  }
  if (deleting) list.splice(index, 1)
  else {
    const { source_id: src, target_id: dest, protocol, port, action } = value
    if (src === dest) {
      error.value = '来源与目标不能为同一台设备。'
      return
    }
    if (
      list.some(
        (item, i) =>
          i !== index &&
          item.source_id === src &&
          item.target_id === dest &&
          item.protocol === protocol &&
          item.port === port,
      )
    ) {
      error.value = '该方向和端口已有访问规则，请编辑原规则。'
      return
    }
    if (
      action === 'allow' &&
      props.room.members.some((m) => m.role === 'observer' && [src, dest].includes(m.device_id))
    ) {
      error.value = '观察者不能参与放行规则。'
      return
    }
    list[index < 0 ? list.length : index] = { ...value }
  }
  if (await props.mutate('rooms/' + props.room.id, 'PATCH', { rules: list })) editing.value = undefined
  else error.value = '规则未保存，请检查设备状态后重试。'
}
</script>

<template>
  <section>
    <div class="head">
      <div>
        <h3>例外规则</h3>
        <p>
          {{
            room.members.length < 2
              ? '分配至少两台设备后可设置。'
              : '按指定方向生效，优先于基础策略。观察者始终隔离。'
          }}
        </p>
      </div>
      <button
        class="primary"
        :disabled="busy || room.deleting || room.members.length < 2 || room.rules.length >= 256"
        @click="edit()"
      >
        <Plus />添加规则
      </button>
    </div>
    <div class="rule" v-for="(rule, i) in room.rules" :key="i">
      <strong :title="nameOf(rule.source_id)">{{ nameOf(rule.source_id) }}</strong>
      <ArrowRight />
      <strong :title="nameOf(rule.target_id)">{{ nameOf(rule.target_id) }}</strong>
      <span>{{ rule.protocol.toUpperCase() }} · {{ rule.port }}</span>
      <span :class="rule.action">{{ rule.action === 'allow' ? '放行' : '拒绝' }}</span>
      <button class="icon-btn" aria-label="编辑规则" :disabled="busy || room.deleting" @click="edit(i)">
        <Pencil />
      </button>
      <button
        class="icon-btn"
        aria-label="删除规则"
        :disabled="busy || room.deleting"
        @click="edit(i, true)"
      >
        <Trash2 />
      </button>
    </div>
    <p class="policy">
      {{
        room.type === 'admin'
          ? '管理房仅允许管理员设备互访。'
          : room.type === 'game'
            ? '游戏房普通成员可以互访。'
            : '隔离房普通成员之间隔离，可以访问房主。'
      }}
      <template v-if="room.type !== 'admin'">
        {{ room.services.length ? '房主与管理员设备的服务端口' : '尚未指定服务端口。' }}
        <span v-for="s in room.services" :key="s.protocol + s.port"
          >{{ s.protocol.toUpperCase() }} {{ s.port }}</span
        >
      </template>
    </p>
    <dialog v-if="editing" ref="dialog" aria-labelledby="rule-heading" @cancel.prevent="close">
      <form class="dialog-body" @submit.prevent="save">
        <h2 id="rule-heading">
          {{ editing.deleting ? '删除规则' : editing.index < 0 ? '添加规则' : '编辑规则' }}
        </h2>
        <p v-if="editing.deleting">
          删除后，从「{{ nameOf(editing.value.source_id) }}」到「{{ nameOf(editing.value.target_id) }}」的
          {{ editing.value.protocol.toUpperCase() }} {{ editing.value.port }} 将恢复房间基础策略。
        </p>
        <template v-else>
          <label
            >来源设备
            <select v-model="editing.value.source_id" required>
              <option v-for="m in room.members" :key="m.device_id" :value="m.device_id">
                {{ nameOf(m.device_id) }} · {{ m.virtual_ip }}
              </option>
            </select>
          </label>
          <label
            >目标设备
            <select v-model="editing.value.target_id" required>
              <option v-for="m in room.members" :key="m.device_id" :value="m.device_id">
                {{ nameOf(m.device_id) }} · {{ m.virtual_ip }}
              </option>
            </select>
          </label>
          <div class="fields">
            <label
              >协议
              <select v-model="editing.value.protocol">
                <option value="tcp">TCP</option>
                <option value="udp">UDP</option>
              </select>
            </label>
            <label
              >端口<input v-model.number="editing.value.port" required type="number" min="1" max="65535"
            /></label>
            <label
              >操作
              <select v-model="editing.value.action">
                <option value="deny">拒绝</option>
                <option value="allow">放行</option>
              </select>
            </label>
          </div>
        </template>
        <p v-if="error" role="alert">{{ error }}</p>
        <div class="buttons">
          <button class="outline" type="button" @click="close" :disabled="busy" autofocus>取消</button>
          <button class="primary" :class="{ danger: editing.deleting }" :disabled="busy">
            {{ editing.deleting ? '确认删除' : '保存规则' }}
          </button>
        </div>
      </form>
    </dialog>
  </section>
</template>

<style scoped>
.head,
.buttons {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
}
.head button {
  flex: none;
}
.buttons {
  margin-top: 22px;
  justify-content: flex-end;
}
.danger {
  background: #c24343;
}
.head h3 {
  margin-bottom: 5px;
}
.head {
  margin-bottom: 16px;
}
.rule {
  display: grid;
  grid-template-columns: minmax(0, 1fr) 20px minmax(0, 1fr) 100px 44px 34px 34px;
  gap: 10px;
  align-items: center;
  padding: 11px 0;
  border-top: 1px solid var(--hair);
  font-size: 13px;
}
.rule strong {
  font-weight: 500;
  text-overflow: ellipsis;
  overflow: hidden;
  white-space: nowrap;
}
.rule svg {
  width: 16px;
  color: var(--muted);
}
.allow {
  color: var(--green);
}
.deny {
  color: #c24343;
}
.policy {
  border-top: 1px solid var(--hair);
  padding-top: 16px;
}
.policy span {
  display: inline-block;
  margin-left: 6px;
  background: var(--light);
  padding: 3px 8px;
  border-radius: 6px;
}
.fields {
  display: grid;
  grid-template-columns: 1fr 1fr 1fr;
  gap: 10px;
}
input,
select {
  display: block;
  width: 100%;
  background: white;
  border: 1px solid #d8dee8;
  border-radius: 8px;
  margin-top: 8px;
  padding: 0 9px;
  height: 38px;
  font: inherit;
  color: inherit;
}
input:focus,
select:focus {
  outline: 2px solid #98aaff;
}
</style>
