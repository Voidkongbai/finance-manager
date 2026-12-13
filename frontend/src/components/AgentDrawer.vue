<script setup lang="ts">
import { onBeforeUnmount, watch } from 'vue'
import { agent } from '../composables/agent'
import AgentChat from './AgentChat.vue'

function onKey(e: KeyboardEvent) {
  if (e.key === 'Escape' && agent.drawerOpen && !agent.settingsOpen) {
    agent.drawerOpen = false
  }
}

watch(
  () => agent.drawerOpen,
  (open) => {
    if (open) window.addEventListener('keydown', onKey)
    else window.removeEventListener('keydown', onKey)
  },
)

onBeforeUnmount(() => window.removeEventListener('keydown', onKey))
</script>

<template>
  <div v-if="agent.drawerOpen" class="agent-drawer-backdrop" @click.self="agent.drawerOpen = false">
    <aside class="agent-drawer" aria-label="AI 财务助手伴随抽屉">
      <AgentChat compact @close="agent.drawerOpen = false" />
    </aside>
  </div>
</template>
