<script setup lang="ts">
defineProps<{ message: string; success?: boolean }>()
</script>
<template>
  <div v-if="message" :class="success ? 'notice' : 'error'" :role="success ? 'status' : 'alert'">
    {{ message }}
  </div>
</template>
