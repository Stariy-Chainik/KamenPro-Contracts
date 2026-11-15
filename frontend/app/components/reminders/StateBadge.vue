<script setup lang="ts">
import type { ColdClientItem } from '~/utils/reminders'
import { formatReminderDay } from '~/utils/reminders'

const props = defineProps<{ item: ColdClientItem }>()

// what is happening with the client, in one word, with the same colours as the log statuses
const state = computed(() => {
  const { decision, replied_at, sent_at, send_after, note } = props.item

  if (decision === 'excluded') {
    return { key: replied_at ? 'refused' : 'excluded', color: 'air-secondary-alert' as const }
  }
  if (decision === 'undelivered') {
    return { key: 'undelivered', color: 'air-primary-alert' as const }
  }
  if (decision === 'sent') {
    return replied_at
      ? { key: 'replied', color: 'air-primary-success' as const }
      : { key: 'sent', color: 'air-secondary-accent' as const, date: sent_at }
  }
  if (decision === 'queued') {
    return send_after && new Date(send_after) > new Date()
      ? { key: 'pending', color: 'air-primary-warning' as const }
      : { key: 'queued', color: 'air-secondary' as const }
  }
  if (decision === 'later') {
    return { key: 'later', color: 'air-secondary' as const }
  }
  return { key: note ? 'returned' : 'new', color: 'air-secondary' as const }
})
</script>

<template>
  <B24Badge
    size="sm"
    :color="state.color"
    :label="state.date ? $t(`page.reminders.cold.state.${state.key}`, { date: formatReminderDay(state.date) }) : $t(`page.reminders.cold.state.${state.key}`)"
  />
</template>
