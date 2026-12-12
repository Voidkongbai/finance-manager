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
let pointerDownOnBackdrop = false
function onBackdropPointerDown(event: PointerEvent) {
  pointerDownOnBackdrop = !props.busy && event.target === dialog.value
}
function onBackdropClick(event: MouseEvent) {
  if (!props.busy && pointerDownOnBackdrop && event.target === dialog.value) emit('close')
  pointerDownOnBackdrop = false
}
</script>
<template>
  <dialog
    ref="dialog"
    :aria-label="title"
    @cancel.prevent="!busy && emit('close')"
    @pointerdown="onBackdropPointerDown"
    @click="onBackdropClick"
  >
    <div class="dialog-body">
      <div class="dialog-heading">
        <h2>{{ title }}</h2>
        <button
          type="button"
          class="text-button dialog-close"
          :disabled="busy"
          aria-label="关闭弹窗"
          @click="emit('close')"
        >
          ✕
        </button>
      </div>
      <div class="dialog-content">
        <slot />
      </div>
    </div>
  </dialog>
</template>
