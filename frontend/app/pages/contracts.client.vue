<script setup lang="ts">
import { CONTRACT_FORM_READY, CONTRACT_LOCAL_ORIGIN } from '#shared/utils/contractEmbed'
import ContractPicker from '~/components/contracts/ContractPicker.vue'

const ready = ref(false)
const formUrl = ref('')
const formFrame = ref<HTMLIFrameElement>()
const formState = ref<'loading' | 'unavailable' | 'ready'>('loading')
let formTimer: ReturnType<typeof setTimeout> | undefined

function openForm(url: string) {
  clearTimeout(formTimer)
  formState.value = 'loading'
  formUrl.value = url
  formTimer = setTimeout(() => { formState.value = 'unavailable' }, 10000)
}

function closeForm() {
  clearTimeout(formTimer)
  formUrl.value = ''
}

async function retryForm() {
  const url = formUrl.value
  closeForm()
  await nextTick()
  openForm(url)
}

function formReady(event: MessageEvent) {
  if (event.origin === CONTRACT_LOCAL_ORIGIN && formFrame.value
    && event.source === formFrame.value.contentWindow && event.data === CONTRACT_FORM_READY) {
    clearTimeout(formTimer)
    formState.value = 'ready'
  }
}

const { t, setLocale, locales } = useI18n()
const { initApp, processErrorGlobal, destroyB24Helper, b24Helper } = useAppInit('Contracts')
onMounted(async () => {
  window.addEventListener('message', formReady)
  try {
    const { $initializeB24Frame } = useNuxtApp()
    await initApp(await $initializeB24Frame(), locales, setLocale)
    ready.value = true
  } catch (error) {
    processErrorGlobal(error)
  }
})
onUnmounted(() => {
  closeForm()
  window.removeEventListener('message', formReady)
  if (b24Helper.value) destroyB24Helper()
})
</script>

<template>
  <B24DashboardPanel id="portal-contracts" :b24ui="{ body: formUrl ? 'p-0 overflow-hidden' : 'p-5 overflow-y-auto' }">
    <template #header>
      <B24DashboardNavbar :title="t('contracts.title')">
        <template #right>
          <B24Button v-if="formUrl" :label="t('contracts.embedded.back')" color="air-secondary" @click="closeForm" />
        </template>
      </B24DashboardNavbar>
    </template>
    <template #body>
      <div v-show="!formUrl" class="mx-auto w-full max-w-5xl">
        <ContractPicker v-if="ready" mode="portal" :disabled="false" @embed="openForm" />
        <B24Skeleton v-else class="h-24" />
      </div>
      <div v-if="formUrl" class="flex h-full min-h-0 flex-1 flex-col">
        <div v-if="formState !== 'ready'" class="space-y-3 p-5">
          <B24Alert :title="t(`contracts.embedded.${formState}`)" color="air-secondary" />
          <B24Button v-if="formState === 'unavailable'" :label="t('contracts.embedded.retry')" color="air-secondary" @click="retryForm" />
        </div>
        <iframe
          v-show="formState === 'ready'"
          ref="formFrame"
          :src="formUrl"
          :title="t('contracts.embedded.frameTitle')"
          sandbox="allow-same-origin allow-scripts allow-downloads"
          referrerpolicy="origin"
          class="block w-full min-h-0 flex-1 border-0"
        />
      </div>
    </template>
  </B24DashboardPanel>
</template>
