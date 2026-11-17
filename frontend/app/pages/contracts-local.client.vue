<script setup lang="ts">
import { CONTRACT_APP_ORIGIN, CONTRACT_FORM_READY } from '#shared/utils/contractEmbed'
import ContractEditor from '~/components/contracts/ContractEditor.vue'
definePageMeta({ layout: 'clear' })
const embedded = window.parent !== window
const trustedParent = !embedded || document.referrer === `${CONTRACT_APP_ORIGIN}/`

onMounted(() => {
  if (embedded && trustedParent) {
    window.parent.postMessage(CONTRACT_FORM_READY, CONTRACT_APP_ORIGIN)
  }
})
</script>

<template>
  <ContractEditor v-if="trustedParent" :embedded="embedded" />
</template>
