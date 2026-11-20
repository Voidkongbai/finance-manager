<script setup lang="ts">
import { reactive, ref } from 'vue'
import type { AssetCategory, AssetFields, AssetItem } from '../utils/physical-assets'

const props = defineProps<{
  item: AssetItem | null
  categories: AssetCategory[]
  day: string
  busy: boolean
}>()
const emit = defineEmits<{ save: [fields: AssetFields]; cancel: [] }>()
const form = reactive({
  name: props.item?.name ?? '',
  category_id: props.item?.category_id ?? 'other',
  location: props.item?.location ?? '',
  emoji: props.item?.emoji ?? '',
  unit_price: props.item?.unit_price ?? '',
  quantity: String(props.item?.quantity ?? 1),
  purchase_date: props.item?.purchase_date ?? '',
  note: props.item?.note ?? '',
})
const initialTags = props.item?.tags.join('\n') ?? ''
const tags = ref(initialTags)

function save() {
  emit('save', {
    ...form,
    quantity: Number(form.quantity),
    purchase_date: form.purchase_date || null,
    tags:
      tags.value === initialTags
        ? (props.item?.tags ?? [])
        : tags.value
            .split(/\r?\n/)
            .map((tag) => tag.trim())
            .filter(Boolean),
  })
}
</script>
<template>
  <form @submit.prevent="save">
    <fieldset class="form-grid" :disabled="busy">
      <label>物件名称<input v-model.trim="form.name" required maxlength="100" /></label>
      <label
        >分类<select v-model="form.category_id">
          <option v-for="category of categories" :key="category.id" :value="category.id">
            {{ category.name }}
          </option>
        </select></label
      >
      <label
        >购入单价（CNY）<input
          v-model.trim="form.unit_price"
          inputmode="decimal"
          required
          maxlength="15"
          pattern="[0-9]+(\.[0-9]{1,2})?"
      /></label>
      <label
        >数量<input v-model="form.quantity" type="number" min="1" max="1000000" step="1" required
      /></label>
      <label
        >购入日期<input v-model="form.purchase_date" type="date" :max="day" /><small v-if="!item"
          >留空使用录入日期</small
        ></label
      >
      <label>存放位置<input v-model="form.location" maxlength="200" /></label>
      <label
        >自定义 emoji<input v-model.trim="form.emoji" maxlength="16" placeholder="跟随分类"
      /></label>
      <label
        >标签<textarea v-model="tags" placeholder="每行一个标签" maxlength="1229" rows="2" />
      </label>
      <label class="form-footer"
        >备注<textarea v-model="form.note" maxlength="2000" rows="3" />
      </label>
      <div class="form-footer assets-actions">
        <button type="submit">{{ busy ? '保存中…' : '保存物件' }}</button>
        <button type="button" class="secondary" @click="emit('cancel')">取消</button>
      </div>
    </fieldset>
  </form>
</template>
