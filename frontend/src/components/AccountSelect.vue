<script setup lang="ts">
import { computed } from 'vue'
import { accountById, ledger } from '../composables/ledger'
import { accountNames } from '../types'
import { accountLabels } from '../utils/finance'
const labels = computed(() => accountLabels(ledger.accounts))
defineProps<{
  modelValue: string
  creditOnly?: boolean
  all?: boolean
  optional?: boolean
  archivedName?: string
  archivedId?: string | null
}>()
defineEmits<{ 'update:modelValue': [value: string] }>()
</script>
<template>
  <select
    :value="
      accountById(modelValue)?.shared_account_id ??
      (archivedName && modelValue === archivedId ? modelValue : '')
    "
    :required="!all && !optional"
    @change="$emit('update:modelValue', ($event.target as HTMLSelectElement).value)"
  >
    <option value="">{{ all ? '全部账户' : optional ? '不指定账户' : '请选择账户' }}</option>
    <option v-if="archivedName && archivedId" :value="archivedId">
      {{ archivedName }}（已停用）
    </option>
    <option
      v-for="account in ledger.accounts.filter((a) => !creditOnly || a.type === 'credit')"
      :key="account.shared_account_id"
      :value="account.shared_account_id"
    >
      {{ labels.get(account.id) }} · {{ accountNames[account.type] }}
    </option>
  </select>
</template>
