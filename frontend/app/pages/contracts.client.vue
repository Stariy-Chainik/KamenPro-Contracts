<script setup lang="ts">
import ContractPicker from '~/components/contracts/ContractPicker.vue'

const ready = ref(false)
const { t, setLocale, locales } = useI18n()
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
onUnmounted(() => { if (b24Helper.value) destroyB24Helper() })
</script>

<template>
  <B24DashboardPanel id="portal-contracts" :b24ui="{ body: 'p-5 overflow-y-auto' }">
    <template #header><B24DashboardNavbar :title="t('contracts.title')" /></template>
    <template #body>
      <div class="mx-auto w-full max-w-5xl">
        <ContractPicker v-if="ready" mode="portal" :disabled="false" />
        <B24Skeleton v-else class="h-24" />
      </div>
    </template>
  </B24DashboardPanel>
</template>
