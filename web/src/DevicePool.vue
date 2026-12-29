<script setup lang="ts">
import { computed } from 'vue'
import { GripVertical, Search, MousePointer2, Ellipsis, MonitorSmartphone, X, ShieldCheck } from '@lucide/vue'
import { ui, matches, assigned, pool, pending, memberships, startDrag, open } from './store'
import { symbol, label } from './model'
const visible = computed(() =>
  pool.value.filter(
    (d) =>
      (ui.filter === '全部' || (ui.filter === '已分配') === assigned.value.has(d.id)) && matches(d, ui.query)
  )
)
</script>
<template>
  <aside class="pool">
    <div class="pool-head">
      <MonitorSmartphone />
      <h2>设备池</h2>
      <span class="count">{{ pool.length }}</span>
      <span class="online">
        <i class="dot" />
        {{ pool.filter((d) => d.online).length }} 在线
      </span>
    </div>
    <label class="search">
      <Search />
      <input v-model="ui.query" placeholder="搜索设备" aria-label="搜索设备" />
      <button v-if="ui.query" @click="ui.query = ''" aria-label="清除搜索"><X /></button>
    </label>
    <div class="tabs pool-tabs">
      <button
        v-for="f in ['全部', '待分配', '已分配']"
        :key="f"
        :class="{ chosen: ui.filter === f }"
        @click="ui.filter = f"
      >
        {{ f }}
        <span v-if="f === '待分配' && pending.length">{{ pending.length }}</span>
      </button>
    </div>
    <div class="pool-body">
      <div
        class="device"
        v-for="d in visible"
        :key="d.id"
        :class="{ dragged: ui.drag === d.id }"
        :data-device="d.id"
        draggable="true"
        @dragstart="startDrag($event, d.id)"
        @dragend="ui.drag = ui.drop = ''"
        @click="open('assign', '', d.id)"
      >
        <GripVertical class="grip" :size="16" />
        <span class="tile">
          <component :is="symbol(d)" />
          <i :class="{ on: d.online }" :title="d.online ? '在线' : '离线'" />
        </span>
        <button class="device-name" :aria-label="'分配 ' + label(d)">
          <strong>
            {{ label(d) }}
            <ShieldCheck v-if="d.admin" :size="14" />
          </strong>
          <small>
            {{ d.platform }}
            <em>·</em>
            <span :class="{ accent: !assigned.has(d.id) }">
              {{ assigned.has(d.id) ? memberships(d.id).length + ' 个房间' : '待分配' }}
            </span>
          </small>
        </button>
        <button class="icon" :aria-label="label(d) + ' 设备设置'" @click.stop="open('device', '', d.id)">
          <Ellipsis :size="18" />
        </button>
      </div>
      <div v-if="!visible.length" class="empty">
        <MonitorSmartphone />
        {{ ui.query ? '未找到匹配的设备' : pool.length ? '暂无此类设备' : '等待设备注册' }}
      </div>
    </div>
    <div class="pool-tip">
      <MousePointer2 :size="15" />
      <span>拖拽设备到房间，或点击分配</span>
    </div>
  </aside>
</template>
