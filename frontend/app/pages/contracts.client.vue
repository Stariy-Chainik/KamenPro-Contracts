<script setup lang="ts">
import ContractEditor from '~/components/contracts/ContractEditor.vue'

const ready = ref(false)
const { setLocale, locales } = useI18n()
const { initApp, processErrorGlobal, destroyB24Helper, b24Helper } = useAppInit('Contracts')
onMounted(async () => {
  try {
    const { $initializeB24Frame } = useNuxtApp()
    await initApp(await $initializeB24Frame(), locales, setLocale)
    ready.value = true
  } catch (error) {
    processErrorGlobal(error)
  }
})
onUnmounted(() => {
  if (b24Helper.value) destroyB24Helper()
})
</script>

<template>
  <ContractEditor v-if="ready" mode="portal" />
  <B24Skeleton v-else class="h-24" />
</template>
