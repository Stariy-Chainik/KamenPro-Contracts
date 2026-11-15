<script setup lang="ts">
import type { ColdChannel } from '~/utils/reminders'
import { channelTitles } from '~/utils/reminders'

const props = defineProps<{ channel: ColdChannel | string }>()

// one colour per messenger, grey for "no chat"; the same classes wherever a channel is shown
const styles: Record<string, string> = {
  telegram: 'bg-sky-100 text-sky-800 dark:bg-sky-900/50 dark:text-sky-200',
  max: 'bg-blue-100 text-blue-800 dark:bg-blue-900/50 dark:text-blue-200',
  whatsapp: 'bg-green-100 text-green-800 dark:bg-green-900/50 dark:text-green-200',
  wazzup: 'bg-violet-100 text-violet-800 dark:bg-violet-900/50 dark:text-violet-200'
}

const label = computed(() => channelTitles[props.channel] || '')
const style = computed(() => styles[props.channel] || 'bg-(--ui-color-background-secondary) text-(--b24ui-typography-description-color)')
</script>

<template>
  <span class="inline-flex items-center whitespace-nowrap rounded-full px-2 py-0.5 text-xs font-medium" :class="style">
    {{ label || $t('page.reminders.cold.noChannel') }}
  </span>
</template>
