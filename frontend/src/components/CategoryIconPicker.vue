<script setup lang="ts">
import { categoryIconGroups, defaultIcon } from '../utils/category-icons'
const model = defineModel<string>({ required: true })
defineProps<{ label?: string }>()
</script>

<template>
  <label>
    {{ label ?? '分类图标' }}
    <select v-model="model" name="icon">
      <option :value="defaultIcon.key">{{ defaultIcon.glyph }} {{ defaultIcon.label }}</option>
      <optgroup v-for="group in categoryIconGroups" :key="group.label" :label="group.label">
        <option v-for="icon in group.icons" :key="icon.key" :value="icon.key">
          {{ icon.glyph }} {{ icon.label }}
        </option>
      </optgroup>
    </select>
  </label>
</template>
