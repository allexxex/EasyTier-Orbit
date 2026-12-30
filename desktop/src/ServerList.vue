<script setup lang="ts">
import { Ellipsis, Plus, Server as ServerIcon, ShieldCheck } from '@lucide/vue'
import { title, status, connected, pausedRooms, type Server } from './servers'
defineProps<{ servers: Server[]; active: Server; disabled: boolean }>()
defineEmits<{ pick: [s: Server]; edit: [s: Server]; add: [] }>()
</script>

<template>
  <aside aria-label="服务器列表">
    <div class="list-head">
      <span>服务器</span>
      <button
        data-testid="add-server"
        title="添加服务器"
        aria-label="添加服务器"
        class="icon-btn"
        :disabled="disabled"
        @click="$emit('add')"
      >
        <Plus />
      </button>
    </div>
    <div class="server-scroll">
      <div
        class="server-item"
        v-for="s in servers"
        :key="s.device || s.admin"
        :class="{ chosen: s === active }"
        data-testid="server-row"
      >
        <button
          data-testid="pick-server"
          class="pick"
          :title="s.device || s.admin"
          :aria-current="s === active ? 'true' : undefined"
          :disabled="disabled"
          @click="$emit('pick', s)"
        >
          <span class="symbol"
            ><ServerIcon v-if="s.device" /><ShieldCheck v-else />
            <i
              class="dot"
              :class="{ ok: connected(s) && !pausedRooms(s), pendingDot: s.stale || s.pending || s.wantPass || pausedRooms(s) }"
            />
          </span>
          <span class="server-name"
            ><strong>{{ title(s) }}</strong>
            <small>{{ status(s) }}</small>
          </span>
        </button>
        <button
          class="icon-btn more"
          data-testid="edit-server"
          :title="'编辑 ' + title(s)"
          :aria-label="'编辑 ' + title(s)"
          :disabled="disabled || !!s.pending"
          @click="$emit('edit', s)"
        >
          <Ellipsis />
        </button>
      </div>
    </div>
  </aside>
</template>
<style scoped>
aside {
  display: flex;
  flex-direction: column;
  width: 208px;
  flex: none;
  padding: 22px 12px;
  min-height: 0;
  border-right: 1px solid var(--hair);
  background: #f8f9fc;
}
.list-head {
  display: flex;
  justify-content: space-between;
  align-items: center;
  padding: 0 5px 12px 12px;
  color: #758197;
  font-size: 12px;
  font-weight: 550;
}
.list-head button,
.more {
  width: 28px;
  height: 28px;
  color: #7b879b;
}
.list-head button:hover,
.more:hover {
  background: #e9edf6;
  color: var(--blue);
}
.server-scroll {
  overflow-y: auto;
  scrollbar-width: thin;
}
.server-item {
  display: flex;
  align-items: center;
  border-radius: 10px;
  margin-bottom: 6px;
  padding: 0 6px 0 0;
  color: #48566e;
}
.server-item:hover {
  background: #eff2f7;
}
.server-item.chosen {
  background: #e9eeff;
  color: #354ed4;
}
.server-item:focus-within {
  outline: 1px solid var(--blue);
  outline-offset: -1px;
}
.pick {
  flex: 1;
  justify-content: flex-start;
  padding: 13px 0 13px 12px;
  gap: 12px;
  min-width: 0;
  overflow: hidden;
  text-align: left;
}
.symbol {
  position: relative;
  display: grid;
  place-items: center;
}
.symbol svg {
  width: 19px;
  height: 19px;
}
.symbol i {
  position: absolute;
  bottom: -3px;
  right: -3px;
  outline: 2px solid #f8f9fc;
  width: 7px;
  height: 7px;
}
.chosen .symbol i {
  outline-color: #e9eeff;
}
.more {
  flex: none;
}
.more svg {
  width: 16px;
}
.server-name {
  min-width: 0;
}
.server-name strong,
.server-name small {
  display: block;
  text-overflow: ellipsis;
  white-space: nowrap;
  overflow: hidden;
}
.server-name strong {
  font-size: 14px;
  line-height: 1.5;
  font-weight: 550;
}
.server-name small {
  font-size: 12px;
  line-height: 1.4;
  margin-top: 3px;
}
.chosen small,
.chosen .more {
  color: #6575aa;
}
dialog aside {
  width: 100%;
  border: 0;
  background: white;
  max-height: calc(100dvh - 140px);
  padding: 0;
}
dialog .list-head {
  justify-content: flex-end;
}
dialog .list-head span {
  display: none;
}
dialog .list-head button {
  width: auto;
  gap: 3px;
  color: var(--blue);
  font-size: 13px;
  padding: 0 8px;
}
dialog .list-head button::after {
  content: '添加服务器';
}
</style>
