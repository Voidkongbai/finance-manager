<script setup lang="ts">
import { categoryIcons } from '../utils/category-icons'
const model = defineModel<string>({ required: true })
defineProps<{ label?: string }>()
</script>

<template>
  <label>
    {{ label ?? '分类图标' }}
    <select v-model="model" name="icon">
      <option v-for="{ key, glyph, label: name } in categoryIcons" :key="key" :value="key">
        {{ glyph }} {{ name }}
      </option>
    </select>
  </label>
</template>
