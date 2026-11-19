<script setup lang="ts">
import { ref, watch, nextTick } from 'vue'
const props = defineProps<{ open: boolean; title: string; busy?: boolean }>()
const emit = defineEmits<{ close: [] }>()
const dialog = ref<HTMLDialogElement>()
watch(
  () => props.open,
  async (value) => {
    await nextTick()
    if (value && !dialog.value?.open) dialog.value?.showModal()
    if (!value && dialog.value?.open) dialog.value?.close()
  },
  { immediate: true },
)
</script>
<template>
  <dialog ref="dialog" :aria-label="title" @cancel.prevent="!busy && emit('close')">
    <div class="dialog-heading">
      <h2>{{ title }}</h2>
      <button
        type="button"
        class="text-button"
        :disabled="busy"
        aria-label="关闭弹窗"
        @click="emit('close')"
      >
        ✕
      </button>
    </div>
    <slot />
  </dialog>
</template>
