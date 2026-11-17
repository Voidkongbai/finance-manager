<script setup lang="ts">
import { ledger } from '../composables/ledger'
import { accountNames } from '../types'
defineProps<{ modelValue: string; creditOnly?: boolean; all?: boolean }>()
defineEmits<{ 'update:modelValue': [value: string] }>()
</script>
<template>
  <select
    :value="modelValue"
    :required="!all"
    @change="$emit('update:modelValue', ($event.target as HTMLSelectElement).value)"
  >
    <option value="">{{ all ? '全部账户' : '请选择账户' }}</option>
    <option
      v-for="account in ledger.accounts.filter((a) => !creditOnly || a.type === 'credit')"
      :key="account.id"
      :value="account.id"
    >
      {{ account.name }} · {{ accountNames[account.type] }}
    </option>
  </select>
</template>
