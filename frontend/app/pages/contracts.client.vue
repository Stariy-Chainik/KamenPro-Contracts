<script setup lang="ts">
import ContractEditor from '~/components/contracts/ContractEditor.vue'
const route = useRoute()
const itemId = computed(() => /^[1-9]\d*$/.test(String(route.query.id ?? '')) ? Number(route.query.id) : undefined)
</script>

<template>
  <ContractEditor mode="portal" :item-id="itemId" />
</template>
