<script setup lang="ts">
import { computed } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { validDateKey } from '../utils/finance'
import TransactionForm from '../components/TransactionForm.vue'

const route = useRoute()
const router = useRouter()
const initialDate = computed(() => (validDateKey(route.query.date) ? route.query.date : undefined))
function complete() {
  router.push('/transactions')
}
</script>

<template>
  <section class="record-view">
    <TransactionForm :key="initialDate" quick :initial-date="initialDate" @finish="complete" />
  </section>
</template>
