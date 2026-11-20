<script setup lang="ts">
import { ref, watch } from 'vue'
import CategoryIconPicker from './CategoryIconPicker.vue'
import { categoryGlyph } from '../utils/category-icons'
import type { AssetCategory } from '../utils/physical-assets'

const props = defineProps<{ categories: AssetCategory[]; busy: boolean }>()
const emit = defineEmits<{
  save: [key: string, fields: { name: string; icon: string }]
  remove: [key: string]
}>()
const selected = ref('')
const name = ref('')
const icon = ref('tag')
const deleting = ref(false)

function choose(key: string) {
  const category = props.categories.find(({ id }) => id === key)
  selected.value = category?.id ?? ''
  name.value = category?.name ?? ''
  icon.value = category?.icon ?? 'tag'
  deleting.value = false
}

watch(
  () => props.categories,
  () => choose(selected.value),
)
</script>

<template>
  <label
    >选择分类
    <select
      :value="selected"
      :disabled="busy"
      @change="choose(($event.target as HTMLSelectElement).value)"
    >
      <option value="">新建分类</option>
      <option v-for="category in categories" :key="category.id" :value="category.id">
        {{ categoryGlyph(category.icon) }} {{ category.name }}
      </option>
    </select>
  </label>
  <form @submit.prevent="emit('save', selected, { name, icon })">
    <fieldset :disabled="busy">
      <label>分类名称<input v-model.trim="name" required maxlength="100" /></label>
      <CategoryIconPicker v-model="icon" />
      <button type="submit">保存分类</button>
    </fieldset>
  </form>
  <template v-if="selected && selected !== 'other'">
    <button
      v-if="!deleting"
      type="button"
      class="text-button"
      :disabled="busy"
      @click="deleting = true"
    >
      移除分类
    </button>
    <div v-else>
      <p class="hint">
        移除后，此分类下的物件会移入兜底分类「{{
          categories.find(({ id }) => id === 'other')?.name
        }}」。
      </p>
      <button type="button" class="secondary" :disabled="busy" @click="emit('remove', selected)">
        确认移除分类
      </button>
      <button type="button" class="text-button" :disabled="busy" @click="deleting = false">
        取消移除
      </button>
    </div>
  </template>
</template>
