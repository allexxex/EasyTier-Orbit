<script setup lang="ts">
import { computed } from 'vue'
import {
  Copy,
  Ellipsis,
  Plus,
  ChevronRight,
  Pencil,
  Trash2,
  CirclePlay,
  CirclePause,
  LockKeyhole,
  UsersRound,
  SlidersHorizontal,
  Hash,
  Network,
} from '@lucide/vue'
import { ui, menu, show, open, copy, nameOf, drop, getDevice, reason } from './store'
import { art, cover, roomState, types, modes, active, type Room } from './model'
import Portrait from './Portrait.vue'
const props = defineProps<{ r: Room }>()
const state = computed(() => roomState(props.r))
const over = computed(() => ui.drop === props.r.id && !!ui.drag)
const fail = computed(() => (over.value && getDevice(ui.drag) ? reason(props.r, getDevice(ui.drag)!) : ''))
function leave(e: DragEvent) {
  if (!(e.currentTarget as HTMLElement).contains(e.relatedTarget as Node)) ui.drop = ''
}
</script>
<template>
  <article
    class="room"
    :class="{ over, raised: ui.menu === r.id, invalid: !!fail }"
    :data-room="r.id"
    @dragover.prevent="ui.drop = r.id"
    @dragleave="leave"
    @drop.prevent="drop(r)"
    @click="show(r.id)"
  >
    <div class="scene">
      <img :src="art[cover(r)]" alt="" draggable="false" />
      <span class="status" :class="{ live: state === '运行中', warn: state === '重试中' }">
        <i class="dot" />
        {{ state }}
      </span>
      <button
        class="kebab"
        :aria-label="r.name + ' 更多操作'"
        :aria-expanded="ui.menu === r.id"
        @click.stop="menu(r.id)"
      >
        <Ellipsis :size="20" />
      </button>
    </div>
    <div v-if="ui.menu === r.id" class="menu card-menu" @click.stop>
      <button @click="open('edit', r.id)">
        <Pencil />
        编辑房间
      </button>
      <button @click="show(r.id, 'rules')">
        <SlidersHorizontal />
        访问规则
      </button>
      <button @click="open('pause', r.id)">
        <component :is="r.enabled ? CirclePause : CirclePlay" />
        {{ r.enabled ? '暂停' : '启用' }}房间
      </button>
      <button class="danger" @click="open('delete', r.id)">
        <Trash2 />
        删除房间
      </button>
    </div>
    <div class="room-body">
      <div class="room-name">
        <button @click.stop="show(r.id)" :title="r.name">{{ r.name }}</button>
        <span class="type" :class="r.type">
          <component :is="modes[r.type]" />
          {{ types[r.type] }}
        </span>
      </div>
      <div class="meta">
        <button
          v-if="r.room_code"
          class="code"
          :title="!r.self_join ? '已关闭自助加入，点击复制房间号' : r.code_only ? '仅凭房间号加入，点击复制' : '复制房间号'"
          @click.stop="copy(r.room_code)"
        >
          <Hash />
          {{ r.room_code }}
          <Copy />
        </button>
        <span v-else>
          <LockKeyhole />
          仅管理员
        </span>
        <b />
        <span>
          <Network />
          {{ r.subnet }}
        </span>
      </div>
      <div class="room-foot">
        <div class="faces">
          <span v-for="m of r.members.slice(0, 5)" :key="m.device_id" :title="nameOf(m.device_id)">
            <Portrait :id="m.device_id" />
          </span>
          <span v-if="r.members.length > 5" class="extra">+{{ r.members.length - 5 }}</span>
          <button
            v-if="!r.deleting"
            class="add"
            :aria-label="'向' + r.name + '添加设备'"
            title="添加设备"
            @click.stop="open('assign', r.id)"
          >
            <Plus :size="15" />
          </button>
        </div>
        <span class="capacity" :title="active(r) + ' 台运行中，已分配 ' + r.members.length + ' 台'">
          <UsersRound :size="15" />
          <strong>{{ r.members.length }}</strong>
          / {{ r.max_members }}
        </span>
        <ChevronRight class="go" :size="18" />
      </div>
    </div>
    <div v-if="over" class="drop-zone">
      <Plus />
      {{ fail || '松开以加入房间' }}
    </div>
  </article>
</template>
