<script setup lang="ts">
import type { B24Frame } from '@bitrix24/b24jssdk'
import type { TableColumn, TabsItem } from '@bitrix24/b24ui-nuxt'
import { h, onMounted, resolveComponent } from 'vue'
import ArrowTopSIcon from '@bitrix24/b24icons-vue/outline/ArrowTopSIcon'
import ArrowDownSIcon from '@bitrix24/b24icons-vue/outline/ArrowDownSIcon'
import SortActivityIcon from '@bitrix24/b24icons-vue/outline/SortActivityIcon'
import type { ColdClientItem, ColdClientsResponse, ColdDecision, ColdDecisionResult, ColdFilters, ColdPreview, ColdSort, ColdTarget, ProcessPipeline, ReminderLogItem, ReminderSettings, ReminderStatus, TodayResponse } from '~/utils/reminders'
import { channelTitles, formatReminderDate } from '~/utils/reminders'

const { t, locale, locales: localesI18n, setLocale } = useI18n()

useHead({
  title: t('page.reminders.title')
})

// region Init ////
const { $logger, initApp, processErrorGlobal } = useAppInit('RemindersPage')
const { $initializeB24Frame } = useNuxtApp()
let $b24: null | B24Frame = null

const apiStore = useApiStore()
const user = useUserStore()
const toast = useToast()
// endregion ////

const tabs = computed(() => [
  { label: t('page.reminders.tabs.today'), slot: 'today' as const, value: 'today' },
  { label: t('page.reminders.tabs.cold'), slot: 'cold' as const, value: 'cold' },
  { label: t('page.reminders.tabs.log'), slot: 'log' as const, value: 'log' },
  { label: t('page.reminders.tabs.settings'), slot: 'settings' as const, value: 'settings' }
] satisfies TabsItem[])
const activeTab = ref('today')

// region Today ////
const today = ref<TodayResponse | null>(null)

async function loadToday() {
  try {
    today.value = await apiStore.getToday()
  } catch (error) {
    $logger.error('Failed to load the today screen', { error })
    toast.add({ title: t('page.reminders.errors.loadToday'), color: 'air-primary-alert' })
  }
}

// the plain-language line about the bot, built from the server's status
const botStatusText = computed(() => {
  const state = today.value?.state
  return state ? t(`page.reminders.today.status.${state.status}`, { from: state.send_from, to: state.send_to, sent: state.sent_today, limit: state.daily_limit }) : ''
})

const botStatusColor = computed(() => {
  const status = today.value?.state.status
  if (status === 'sending') return 'air-primary-success'
  if (status === 'test' || status === 'limit') return 'air-primary-warning'
  return 'air-secondary'
})

// the tiles open the matching list on the clients tab
function openList(filters: Partial<ColdFilters>) {
  openStat(filters)
  activeTab.value = 'cold'
}
// endregion ////

// region Cold clients ////
const cold = ref<ColdClientsResponse | null>(null)
const isColdLoading = ref(false)
const isSendOpen = ref(false)
const sendTarget = ref<ColdTarget | null>(null)
const sendPreview = ref<ColdPreview | null>(null)
const coldPage = ref(1)
const selectedIds = ref<number[]>([])

const emptyColdFilters = (): ColdFilters => ({
  decision: 'new',
  reply: '',
  bucket: '',
  channel: '',
  manager: '',
  source: '',
  amount_min: '',
  amount_max: '',
  created_from: '',
  created_to: '',
  sort: 'last_contact',
  order: 'desc'
})
const coldFilters = ref<ColdFilters>(emptyColdFilters())

// Sorting from the table header: ascending → descending → off; the server sorts the whole list
const B24Button = resolveComponent('B24Button')

function toggleSort(key: ColdSort) {
  const { sort, order } = coldFilters.value
  const next = sort !== key ? 'asc' : order === 'asc' ? 'desc' : ''
  coldFilters.value = { ...coldFilters.value, sort: next ? key : '', order: next }
}

function sortableHeader(key: ColdSort, label: string) {
  const active = coldFilters.value.sort === key
  const icon = active ? (coldFilters.value.order === 'desc' ? ArrowDownSIcon : ArrowTopSIcon) : SortActivityIcon
  // B24Button has no trailing icon prop; the arrow goes into its trailing slot
  return h(B24Button, {
    color: 'air-tertiary-no-accent',
    size: 'xs',
    label,
    class: active ? '-mx-2 font-(--ui-font-weight-medium)' : '-mx-2',
    title: t('page.reminders.cold.sortHint'),
    onClick: () => toggleSort(key)
  }, {
    trailing: () => h(icon, { class: ['size-4 shrink-0', active ? '' : 'opacity-40'] })
  })
}

// B24Select needs a non-empty value for "all"
const ALL = 'all'
const selectValue = (key: 'channel' | 'manager' | 'source') => computed({
  get: () => coldFilters.value[key] || ALL,
  set: (value: string) => {
    coldFilters.value[key] = value === ALL ? '' : value
  }
})
const channelFilter = selectValue('channel')
const managerFilter = selectValue('manager')
const sourceFilter = selectValue('source')

const decisionItems = computed(() => (['new', 'later', 'queued', 'undelivered', 'excluded', 'sent'] as ColdDecision[]).map(value => ({
  label: t(`page.reminders.cold.decision.${value}`),
  value
})))
const channelTitle = (channel: string) => channelTitles[channel] || channel
const channelItems = computed(() => [
  { label: t('page.reminders.cold.allChannels'), value: ALL },
  { label: t('page.reminders.cold.hasChannel'), value: 'any' },
  ...Object.entries(channelTitles).map(([value, label]) => ({ label, value })),
  { label: t('page.reminders.cold.noChannel'), value: 'none' }
])
const managerItems = computed(() => [
  { label: t('page.reminders.cold.allManagers'), value: ALL },
  ...(cold.value?.managers ?? []).map(manager => ({ label: manager.name || `#${manager.id}`, value: String(manager.id) }))
])
const sourceItems = computed(() => [
  { label: t('page.reminders.cold.allSources'), value: ALL },
  ...(cold.value?.sources ?? []).map(source => ({ label: source.name || source.id, value: source.id }))
])

// the summary cards are shortcuts to the lists they count
const coldStats = computed(() => {
  const summary = cold.value?.summary
  const { decision, channel, bucket } = coldFilters.value
  const isNew = decision === 'new' && !bucket

  return [
    { key: 'undecided', label: t('page.reminders.cold.statUndecided'), value: summary?.undecided ?? 0, active: isNew && !channel, filters: {} },
    { key: 'reachable', label: t('page.reminders.cold.statReachable'), value: summary?.reachable ?? 0, active: isNew && channel === 'any', filters: { channel: 'any' } },
    { key: 'noChannel', label: t('page.reminders.cold.statNoChannel'), value: summary?.no_channel ?? 0, active: isNew && channel === 'none', filters: { channel: 'none' } },
    { key: 'queued', label: t('page.reminders.cold.statQueued'), value: summary?.queued ?? 0, active: decision === 'queued' && !channel && !bucket, filters: { decision: 'queued' as ColdDecision } },
    { key: 'undelivered', label: t('page.reminders.cold.statUndelivered'), value: summary?.undelivered ?? 0, active: decision === 'undelivered', filters: { decision: 'undelivered' as ColdDecision } },
    { key: 'replied', label: t('page.reminders.cold.statReplied', { sent: summary?.sent ?? 0 }), value: summary?.replied ?? 0, active: coldFilters.value.reply === 'yes', filters: { decision: 'sent' as ColdDecision, reply: 'yes' } }
  ]
})

function openStat(filters: Partial<ColdFilters>) {
  coldFilters.value = { ...emptyColdFilters(), ...filters }
}

const isSentList = computed(() => coldFilters.value.decision === 'sent' || coldFilters.value.decision === 'excluded')
const canSend = computed(() => !isSentList.value)
const isUndeliveredList = computed(() => coldFilters.value.decision === 'undelivered')

// the rarely used filters hide behind one button; they stay open while any of them is set
const extraFilterKeys = ['source', 'amount_min', 'amount_max', 'created_from', 'created_to'] as const
const hasExtraFilters = computed(() => extraFilterKeys.some(key => coldFilters.value[key]))
const showExtraFilters = ref(false)
const extraFiltersOpen = computed(() => showExtraFilters.value || hasExtraFilters.value)

// an empty list says what would fill it
const coldEmptyText = computed(() => {
  const { decision, ...rest } = coldFilters.value
  const filtered = rest.bucket || rest.channel || rest.manager || rest.reply || hasExtraFilters.value
  return t(`page.reminders.cold.emptyList.${filtered ? 'filtered' : decision}`)
})

// Column widths follow the content: the table is as wide as the panel, long deal titles are
// cut with an ellipsis (the full text shows on hover), the amount and dates stay on one line.
const col = (width: string) => ({ class: { th: width, td: width } })

const coldColumns = computed<TableColumn<ColdClientItem>[]>(() => [
  { id: 'select', header: '', meta: col('w-10') },
  { accessorKey: 'contact_name', header: t('page.reminders.log.client'), meta: col('w-[18%] min-w-36 overflow-hidden') },
  { accessorKey: 'deal_title', header: t('page.reminders.cold.deal'), meta: col('w-[480px] overflow-hidden') },
  { accessorKey: 'deal_amount', header: () => sortableHeader('amount', t('page.reminders.cold.amount')), meta: col('w-32 whitespace-nowrap text-right') },
  { accessorKey: 'manager_name', header: t('page.reminders.log.manager'), meta: col('w-40') },
  { accessorKey: 'last_communication_at', header: () => sortableHeader('last_contact', t('page.reminders.log.lastContact')), meta: col('w-40 whitespace-nowrap') },
  { accessorKey: 'channel', header: t('page.reminders.log.channel'), meta: col('w-28') },
  ...(isSentList.value ? [{ id: 'reply', header: t('page.reminders.cold.reply'), meta: col('w-[22%] min-w-52') }] : []),
  ...(isUndeliveredList.value ? [{ id: 'result', header: t('page.reminders.cold.cause'), meta: col('w-[22%] min-w-52') }] : [])
])

function formatDay(day: string | null) {
  return day ? new Date(`${day}T00:00:00`).toLocaleDateString(locale.value, { day: 'numeric', month: 'long' }) : ''
}

const coldPages = computed(() => Math.max(Math.ceil((cold.value?.total ?? 0) / (cold.value?.page_size ?? 50)), 1))

function bucketLabel(bucket: ColdClientsResponse['buckets'][number]) {
  return bucket.to === null
    ? t('page.reminders.cold.bucketOlder', { from: bucket.from })
    : t('page.reminders.cold.bucketRange', { from: bucket.from, to: bucket.to })
}

// ticks outlive the page they were made on: the rows are remembered for the confirmation of an action
const selectedItems = new Map<number, ColdClientItem>()

function rememberSelected() {
  for (const item of cold.value?.items ?? []) {
    if (selectedIds.value.includes(item.id)) {
      selectedItems.set(item.id, item)
    }
  }
}

function toggleSelected(id: number, checked: boolean) {
  selectedIds.value = checked
    ? [...selectedIds.value.filter(selected => selected !== id), id]
    : selectedIds.value.filter(selected => selected !== id)
  rememberSelected()
}

// the header box speaks for the open page only
const allSelected = computed(() => !!cold.value?.items.length && cold.value.items.every(item => selectedIds.value.includes(item.id)))

function toggleAll(checked: boolean) {
  const page = (cold.value?.items ?? []).map(item => item.id)
  const others = selectedIds.value.filter(id => !page.includes(id))
  selectedIds.value = checked ? [...others, ...page] : others
  rememberSelected()
}

function clearSelected() {
  selectedIds.value = []
  selectedItems.clear()
}

function formatAmount(item: ColdClientItem) {
  return `${item.deal_amount.toLocaleString('ru-RU')} ${item.deal_currency}`.trim()
}

async function loadCold() {
  isColdLoading.value = true
  try {
    cold.value = await apiStore.getColdClients(coldFilters.value, coldPage.value)
    rememberSelected()
  } catch (error) {
    $logger.error('Failed to load cold clients', { error })
    toast.add({ title: t('page.reminders.errors.loadCold'), color: 'air-primary-alert' })
  } finally {
    isColdLoading.value = false
  }
}

function selectBucket(key: string) {
  coldFilters.value.bucket = coldFilters.value.bucket === key ? '' : key
}

function resetColdFilters() {
  coldFilters.value = emptyColdFilters()
}

watch(coldFilters, () => {
  // another filter is another list: its ticks start anew
  clearSelected()

  if (coldPage.value === 1) {
    loadCold()
  } else {
    coldPage.value = 1
  }
}, { deep: true })
watch(coldPage, loadCold)

async function refreshAfterSend() {
  // the admin may already be ticking the next clients: the ticks stay
  await Promise.all([loadCold(), loadLogs(), loadToday()])
}

function sendToast(result: ColdDecisionResult) {
  const counts = { updated: result.updated, skipped: result.skipped_no_channel }

  if (!result.run) {
    return t('page.reminders.cold.decided', counts)
  }

  if (savedMode.value === 'test') {
    return t('page.reminders.cold.sendDryRun', counts)
  }

  if (result.outside_window) {
    return t('page.reminders.cold.sendOutside', { ...counts, from: settings.value?.send_from ?? '' })
  }

  return t('page.reminders.cold.sendScheduled', { ...counts, minutes: Math.round((result.run.delay ?? 0) / 60) })
}

async function decide(decision: ColdDecision, target: ColdTarget) {
  try {
    const result = await apiStore.decideColdClients(decision, target)
    toast.add({ title: sendToast(result), color: 'air-primary-success' })
    clearSelected()
    await Promise.all([loadCold(), loadToday()])

    if (result.run?.status === 'queued') {
      // the run starts after the time to cancel and works through the clients with pauses
      const delay = (result.run.delay ?? 0) * 1000
      setTimeout(refreshAfterSend, delay + 10000)
      setTimeout(refreshAfterSend, delay + 70000)
    } else if (result.run) {
      await loadLogs()
    }
  } catch (error) {
    $logger.error('Failed to save the decision', { error })
    toast.add({ title: t('page.reminders.errors.decide'), color: 'air-primary-alert' })
  }
}

async function openSend(target: ColdTarget) {
  sendTarget.value = target
  sendPreview.value = null
  isSendOpen.value = true

  try {
    sendPreview.value = await apiStore.previewColdClients(target)
  } catch (error) {
    $logger.error('Failed to load the send preview', { error })
    isSendOpen.value = false
    toast.add({ title: t('page.reminders.errors.preview'), color: 'air-primary-alert' })
  }
}

async function confirmSend() {
  isSendOpen.value = false

  if (sendTarget.value) {
    await decide('queued', sendTarget.value)
  }
}

// closing deals is the one action the bot cannot take back: a confirmation lists what goes
const isCloseOpen = ref(false)
const closeTargets = computed(() => selectedIds.value.flatMap(id => selectedItems.get(id) ?? []))
const closeTotal = computed(() => {
  const total = closeTargets.value.reduce((sum, item) => sum + item.deal_amount, 0)
  const currency = closeTargets.value.find(item => item.deal_currency)?.deal_currency ?? ''
  return `${total.toLocaleString('ru-RU')} ${currency}`.trim()
})

async function closeDeals() {
  isCloseOpen.value = false

  try {
    const result = await apiStore.closeColdDeals(selectedIds.value)
    toast.add({
      title: t('page.reminders.cold.closed', result),
      color: result.failed ? 'air-primary-warning' : 'air-primary-success'
    })
    clearSelected()
    await Promise.all([loadCold(), loadToday(), loadLogs()])
  } catch (error) {
    $logger.error('Failed to close deals', { error })
    toast.add({ title: t('page.reminders.errors.close'), color: 'air-primary-alert' })
  }
}

async function handOver(ids: number[] = selectedIds.value) {
  try {
    const result = await apiStore.handOverColdClients(ids)
    toast.add({
      title: t('page.reminders.cold.handedOver', result),
      color: result.failed ? 'air-primary-warning' : 'air-primary-success'
    })

    if (ids === selectedIds.value) {
      clearSelected()
    }

    await Promise.all([loadCold(), loadToday()])
  } catch (error) {
    $logger.error('Failed to hand clients over', { error })
    toast.add({ title: t('page.reminders.errors.handOver'), color: 'air-primary-alert' })
  }
}

async function scanCold() {
  try {
    const result = await apiStore.scanColdClients()
    toast.add({
      title: result.status === 'queued'
        ? t('page.reminders.cold.scanQueued')
        : t('page.reminders.cold.scanDone', { found: result.found ?? 0 }),
      color: 'air-primary-success'
    })
    setTimeout(loadCold, result.status === 'queued' ? 5000 : 0)
  } catch (error: unknown) {
    const message = (error as { data?: { error?: string } })?.data?.error
    $logger.error('Failed to scan cold clients', { error })
    toast.add({ title: message || t('page.reminders.errors.scan'), color: 'air-primary-alert' })
  }
}

async function openDeal(dealId: number) {
  await $b24?.slider.openPath($b24.slider.getUrl(`/crm/deal/details/${dealId}/`))
}
// endregion ////

// region Log ////
const logs = ref<ReminderLogItem[]>([])
const statusFilter = ref<'all' | ReminderStatus>('all')
const isLogLoading = ref(false)

const statusFilterItems = computed(() => [
  { label: t('page.reminders.status.all'), value: 'all' },
  { label: t('page.reminders.status.sent'), value: 'sent' },
  { label: t('page.reminders.status.test'), value: 'test' },
  { label: t('page.reminders.status.skipped'), value: 'skipped' },
  { label: t('page.reminders.status.error'), value: 'error' },
  { label: t('page.reminders.status.closed'), value: 'closed' }
])

const statusColor: Record<ReminderStatus, 'air-primary-success' | 'air-secondary-accent' | 'air-secondary' | 'air-primary-alert' | 'air-secondary-alert'> = {
  sent: 'air-primary-success',
  test: 'air-secondary-accent',
  skipped: 'air-secondary',
  error: 'air-primary-alert',
  closed: 'air-secondary-alert'
}


const columns = computed<TableColumn<ReminderLogItem>[]>(() => [
  { accessorKey: 'created_at', header: t('page.reminders.log.date') },
  { accessorKey: 'contact_name', header: t('page.reminders.log.client') },
  { accessorKey: 'manager_name', header: t('page.reminders.log.manager') },
  { accessorKey: 'last_communication_at', header: t('page.reminders.log.lastContact') },
  { accessorKey: 'channel', header: t('page.reminders.log.channel') },
  { accessorKey: 'status', header: t('page.reminders.log.status') },
  { accessorKey: 'text', header: t('page.reminders.log.message') }
])

async function loadLogs() {
  isLogLoading.value = true
  try {
    const status = statusFilter.value === 'all' ? undefined : statusFilter.value
    logs.value = (await apiStore.getReminderLogs(status)).items
  } catch (error) {
    $logger.error('Failed to load reminder log', { error })
    toast.add({ title: t('page.reminders.errors.loadLog'), color: 'air-primary-alert' })
  } finally {
    isLogLoading.value = false
  }
}

watch(statusFilter, loadLogs)

async function openContact(contactId: number) {
  await $b24?.slider.openPath($b24.slider.getUrl(`/crm/contact/details/${contactId}/`))
}

async function runNow() {
  try {
    const result = await apiStore.runReminders()

    if (result.error) {
      toast.add({ title: result.error, color: 'air-primary-alert' })
      return
    }

    toast.add({
      title: result.status === 'queued'
        ? t('page.reminders.run.queued')
        : t('page.reminders.run.done', { sent: result.sent ?? 0, test: result.test ?? 0, skipped: result.skipped ?? 0, errors: result.errors ?? 0 }),
      color: 'air-primary-success'
    })

    // the queued run usually finishes within seconds
    setTimeout(() => Promise.all([loadLogs(), loadToday(), loadCold()]), result.status === 'queued' ? 5000 : 0)
  } catch (error) {
    $logger.error('Failed to run reminders', { error })
    toast.add({ title: t('page.reminders.errors.run'), color: 'air-primary-alert' })
  }
}
// endregion ////

// region Settings ////
const settings = ref<ReminderSettings | null>(null)
// the form holds unsaved changes; the bot works by what the server has
const savedMode = ref<ReminderSettings['mode'] | null>(null)

const replyHandlingItems = computed(() => [
  { label: t('page.reminders.settings.replyManager'), description: t('page.reminders.settings.replyManagerHint'), value: 'manager' },
  { label: t('page.reminders.settings.replyAdmin'), description: t('page.reminders.settings.replyAdminHint'), value: 'admin' }
])

const modeItems = computed(() => [
  { label: t('page.reminders.settings.modeTest'), description: t('page.reminders.settings.modeTestHint'), value: 'test' },
  { label: t('page.reminders.settings.modeLive'), description: t('page.reminders.settings.modeLiveHint'), value: 'live' }
])

async function loadSettings() {
  settings.value = await apiStore.getReminderSettings()
  savedMode.value = settings.value.mode
}

function toggleWorkStage(stageId: string, checked: boolean) {
  if (!settings.value) {
    return
  }

  const stages = new Set(settings.value.work_stages)
  if (checked) {
    stages.add(stageId)
  } else {
    stages.delete(stageId)
  }
  settings.value.work_stages = [...stages]
}

// funnels of the smart processes take a few dozen calls: loaded once, when the settings tab opens
const processPipelines = ref<ProcessPipeline[] | null>(null)

async function loadProcessStages() {
  if (processPipelines.value !== null) {
    return
  }

  try {
    processPipelines.value = (await apiStore.getProcessStages()).processes
  } catch (error) {
    $logger.error('Failed to load smart process stages', { error })
    processPipelines.value = []
  }
}

watch(activeTab, (tab) => {
  if (tab === 'settings') {
    loadProcessStages()
  }
})

function toggleProcessStage(stageKey: string, checked: boolean) {
  if (!settings.value) {
    return
  }

  const stages = new Set(settings.value.process_stages)
  if (checked) {
    stages.add(stageKey)
  } else {
    stages.delete(stageKey)
  }
  settings.value.process_stages = [...stages]
}

function toggleBusyProcess(typeId: number, checked: boolean) {
  if (!settings.value) {
    return
  }

  const processes = new Set(settings.value.busy_smart_processes)
  if (checked) {
    processes.add(typeId)
  } else {
    processes.delete(typeId)
  }
  settings.value.busy_smart_processes = [...processes]
}

function toggleLine(lineId: number, checked: boolean) {
  if (!settings.value) {
    return
  }

  const lines = new Set(settings.value.allowed_lines)
  if (checked) {
    lines.add(lineId)
  } else {
    lines.delete(lineId)
  }
  settings.value.allowed_lines = [...lines]
}

async function saveSettings() {
  if (!settings.value) {
    return
  }

  try {
    settings.value = await apiStore.saveReminderSettings(settings.value)
    savedMode.value = settings.value.mode
    toast.add({ title: t('page.reminders.settings.saved'), color: 'air-primary-success' })
  } catch (error: unknown) {
    const message = (error as { data?: { error?: string } })?.data?.error
    $logger.error('Failed to save reminder settings', { error })
    toast.add({ title: message || t('page.reminders.errors.save'), color: 'air-primary-alert' })
  }
}
// endregion ////

const isLoading = ref(false)
const isInit = ref(false)

onMounted(async () => {
  try {
    isLoading.value = true
    $b24 = await $initializeB24Frame()
    await initApp($b24, localesI18n, setLocale)
    await $b24.parent.setTitle(t('page.reminders.title'))

    await Promise.all([loadSettings(), loadLogs(), loadCold(), loadToday()])
    isInit.value = true
  } catch (error) {
    processErrorGlobal(error)
  } finally {
    isLoading.value = false
  }
})
</script>

<template>
  <B24DashboardPanel id="home" :b24ui="{ body: 'p-4 sm:p-5 scrollbar-transparent' }">
    <template #header>
      <B24DashboardNavbar :title="$t('page.reminders.title')">
        <template #right>
          <B24Badge
            v-if="savedMode"
            :label="savedMode === 'live' ? $t('page.reminders.settings.modeLive') : $t('page.reminders.settings.modeTest')"
            :color="savedMode === 'live' ? 'air-primary-alert' : 'air-primary-warning'"
          />
          <B24Button
            v-if="isInit && user.isAdmin"
            size="sm"
            color="air-primary"
            :label="$t('page.reminders.run.button')"
            loading-auto
            @click="runNow"
          />
        </template>
      </B24DashboardNavbar>
    </template>

    <template #body>
      <div v-if="isLoading" class="flex flex-col gap-4">
        <B24Skeleton class="h-[60px] w-full" />
        <B24Skeleton class="h-[300px] w-full" />
      </div>

      <B24Tabs v-else-if="isInit" v-model="activeTab" :items="tabs" class="w-full min-w-0" :b24ui="{ root: 'items-stretch', content: 'min-w-0 max-w-full' }">
        <template #today>
          <div v-if="today" class="flex flex-col gap-5 pt-2">
            <B24Alert
              v-if="!today.stages_selected"
              color="air-primary-warning"
              :title="$t('page.reminders.cold.selectStages')"
            />

            <div class="grid grid-cols-2 gap-3 md:grid-cols-3 lg:grid-cols-5">
              <B24Card role="button" tabindex="0" class="cursor-pointer" @click="openList({})" @keydown.enter="openList({})">
                <div class="text-3xl font-semibold">{{ today.counts.undecided.toLocaleString('ru-RU') }}</div>
                <div class="text-(--b24ui-typography-description-color) text-sm">{{ $t('page.reminders.today.undecided') }}</div>
              </B24Card>
              <B24Card role="button" tabindex="0" class="cursor-pointer" @click="activeTab = 'log'" @keydown.enter="activeTab = 'log'">
                <div class="text-3xl font-semibold">{{ today.counts.sent_today }}</div>
                <div class="text-(--b24ui-typography-description-color) text-sm">
                  {{ $t('page.reminders.today.sentToday') }}
                  <span v-if="today.counts.test_today"> · {{ $t('page.reminders.today.testToday', { count: today.counts.test_today }) }}</span>
                </div>
              </B24Card>
              <B24Card role="button" tabindex="0" class="cursor-pointer" @click="openList({ decision: 'sent', reply: 'yes' })" @keydown.enter="openList({ decision: 'sent', reply: 'yes' })">
                <div class="text-3xl font-semibold">{{ today.counts.replied_today }}</div>
                <div class="text-(--b24ui-typography-description-color) text-sm">{{ $t('page.reminders.today.repliedToday') }}</div>
              </B24Card>
              <B24Card role="button" tabindex="0" class="cursor-pointer" :class="{ 'ring-2 ring-amber-400': today.counts.awaiting_hand_over }" @click="openList({ decision: 'sent', reply: 'yes' })" @keydown.enter="openList({ decision: 'sent', reply: 'yes' })">
                <div class="text-3xl font-semibold">{{ today.counts.awaiting_hand_over }}</div>
                <div class="text-(--b24ui-typography-description-color) text-sm">{{ $t('page.reminders.today.awaiting') }}</div>
              </B24Card>
              <B24Card role="button" tabindex="0" class="cursor-pointer" :class="{ 'ring-2 ring-red-400': today.counts.undelivered }" @click="openList({ decision: 'undelivered' })" @keydown.enter="openList({ decision: 'undelivered' })">
                <div class="text-3xl font-semibold">{{ today.counts.undelivered }}</div>
                <div class="text-(--b24ui-typography-description-color) text-sm">{{ $t('page.reminders.today.undelivered') }}</div>
              </B24Card>
            </div>

            <div class="grid gap-4 lg:grid-cols-[minmax(0,2fr)_minmax(0,1fr)]">
              <B24Card>
                <div class="flex flex-col gap-3">
                  <div class="text-base font-semibold">{{ $t('page.reminders.today.attention') }}</div>

                  <p v-if="!today.replies.length && !today.errors.length" class="text-(--b24ui-typography-description-color) text-sm">
                    {{ $t('page.reminders.today.nothingToDo') }}
                  </p>

                  <div v-for="item in today.replies" :key="item.id" class="flex flex-wrap items-start justify-between gap-3 rounded-md bg-(--ui-color-background-secondary) p-3">
                    <div class="flex min-w-0 flex-1 flex-col gap-1">
                      <div class="flex flex-wrap items-center gap-2 text-sm">
                        <B24Link @click="openContact(item.contact_id)">{{ item.contact_name || `#${item.contact_id}` }}</B24Link>
                        <RemindersChannelBadge :channel="item.channel" />
                        <span class="text-(--b24ui-typography-description-color) text-xs">{{ formatReminderDate(item.replied_at) }}</span>
                      </div>
                      <div class="whitespace-pre-wrap text-sm">{{ item.reply_text }}</div>
                      <div class="text-(--b24ui-typography-description-color) text-xs">
                        <B24Link @click="openDeal(item.deal_id)">{{ item.deal_title || `#${item.deal_id}` }}</B24Link>
                        · {{ formatAmount(item) }}<span v-if="item.manager_name"> · {{ item.manager_name }}</span>
                      </div>
                    </div>
                    <B24Button
                      v-if="user.isAdmin"
                      size="sm"
                      color="air-primary"
                      :label="$t('page.reminders.today.handOverOne')"
                      loading-auto
                      @click="handOver([item.id])"
                    />
                  </div>

                  <div v-if="today.errors.length" class="flex flex-col gap-2">
                    <div class="text-sm font-medium">{{ $t('page.reminders.today.errors') }}</div>
                    <div v-for="log in today.errors" :key="log.id" class="flex flex-wrap items-center gap-2 text-sm">
                      <B24Badge size="sm" color="air-primary-alert" :label="$t('page.reminders.status.error')" />
                      <B24Link @click="openContact(log.contact_id)">{{ log.contact_name || `#${log.contact_id}` }}</B24Link>
                      <span class="text-(--b24ui-typography-description-color) text-xs">{{ formatReminderDate(log.created_at) }} · <span :title="log.reason">{{ log.result || log.reason }}</span></span>
                    </div>
                  </div>
                </div>
              </B24Card>

              <B24Card>
                <div class="flex flex-col gap-3 text-sm">
                  <div class="flex items-center justify-between gap-2">
                    <span class="text-base font-semibold">{{ $t('page.reminders.today.botState') }}</span>
                    <B24Badge :color="botStatusColor" :label="$t(`page.reminders.today.statusShort.${today.state.status}`)" />
                  </div>
                  <p>{{ botStatusText }}</p>
                  <p v-if="today.state.queued">
                    {{ $t('page.reminders.today.queueLine', { queued: today.state.queued, date: formatDay(today.state.finish_date) }) }}
                  </p>
                  <p v-if="today.state.mode === 'live'">
                    {{ $t('page.reminders.today.limitLine', { left: today.state.daily_left, limit: today.state.daily_limit }) }}
                  </p>
                  <p class="text-(--b24ui-typography-description-color)">
                    {{ $t('page.reminders.today.window', { from: today.state.send_from, to: today.state.send_to, days: $t(today.state.send_weekends ? 'page.reminders.today.everyDay' : 'page.reminders.today.weekdays') }) }}
                  </p>
                  <p class="text-(--b24ui-typography-description-color)">
                    {{ $t('page.reminders.today.lastScan', { date: formatReminderDate(today.state.last_scan_at) }) }} · {{ $t('page.reminders.today.repliesChecked') }}
                  </p>
                  <div class="flex flex-wrap gap-2 pt-1">
                    <B24Button size="sm" color="air-secondary" :label="$t('page.reminders.today.openClients')" @click="openList({})" />
                    <B24Button size="sm" color="air-tertiary" :label="$t('page.reminders.tabs.settings')" @click="activeTab = 'settings'" />
                  </div>
                </div>
              </B24Card>
            </div>
          </div>
        </template>

        <template #cold>
          <div v-if="cold" class="flex flex-col gap-4 pt-2">
            <B24Alert
              v-if="!cold.stages_selected"
              color="air-primary-warning"
              :title="$t('page.reminders.cold.selectStages')"
            />

            <div class="grid grid-cols-2 gap-3 md:grid-cols-3 lg:grid-cols-6">
              <B24Card
                v-for="stat in coldStats"
                :key="stat.key"
                role="button"
                tabindex="0"
                class="cursor-pointer"
                :class="{ 'ring-2 ring-blue-500': stat.active }"
                @click="openStat(stat.filters)"
                @keydown.enter="openStat(stat.filters)"
              >
                <div class="text-2xl font-semibold">
                  {{ stat.value.toLocaleString('ru-RU') }}
                </div>
                <div class="text-(--b24ui-typography-description-color) text-sm">
                  {{ stat.label }}
                </div>
              </B24Card>
            </div>

            <div v-if="cold.summary.pending" class="flex flex-wrap items-center gap-3">
              <B24Alert
                class="min-w-0 flex-1"
                color="air-primary-warning"
                :title="$t('page.reminders.cold.pending', { count: cold.summary.pending, date: formatReminderDate(cold.summary.pending_until) })"
              />
              <B24Button
                v-if="user.isAdmin"
                color="air-secondary"
                :label="$t('page.reminders.cold.pendingCancel')"
                loading-auto
                @click="decide('new', { pending: true })"
              />
            </div>

            <div v-if="cold.summary.awaiting_hand_over" class="flex flex-wrap items-center gap-3">
              <B24Alert
                class="min-w-0 flex-1"
                color="air-primary-warning"
                :title="$t('page.reminders.cold.awaitingHandOver', { count: cold.summary.awaiting_hand_over })"
              />
              <B24Button
                color="air-secondary"
                :label="$t('page.reminders.cold.showReplies')"
                @click="openStat({ decision: 'sent', reply: 'yes' })"
              />
            </div>

            <p v-if="cold.summary.queued" class="text-sm">
              {{ $t('page.reminders.cold.queueEta', { days: cold.summary.queue_days }) }}
            </p>

            <div class="flex flex-wrap items-center gap-2">
              <span class="text-sm">{{ $t('page.reminders.cold.silence') }}</span>
              <B24Button
                v-for="bucket in cold.buckets"
                :key="bucket.key"
                size="sm"
                :color="coldFilters.bucket === bucket.key ? 'air-primary' : 'air-secondary'"
                :label="`${bucketLabel(bucket)}: ${bucket.count}`"
                @click="selectBucket(bucket.key)"
              />
            </div>

            <div class="flex flex-wrap items-end gap-3">
              <B24FormField :label="$t('page.reminders.cold.list')">
                <B24Select v-model="coldFilters.decision" :items="decisionItems" class="w-44" />
              </B24FormField>
              <B24FormField :label="$t('page.reminders.log.manager')">
                <B24Select v-model="managerFilter" :items="managerItems" class="w-44" />
              </B24FormField>
              <B24FormField :label="$t('page.reminders.log.channel')">
                <B24Select v-model="channelFilter" :items="channelItems" class="w-36" />
              </B24FormField>
              <B24Button
                color="air-tertiary"
                :label="extraFiltersOpen ? $t('page.reminders.cold.lessFilters') : $t('page.reminders.cold.moreFilters')"
                :disabled="hasExtraFilters"
                @click="showExtraFilters = !showExtraFilters"
              />
              <B24Button color="air-tertiary" :label="$t('page.reminders.cold.reset')" @click="resetColdFilters" />
            </div>

            <div v-if="extraFiltersOpen" class="flex flex-wrap items-end gap-3">
              <B24FormField :label="$t('page.reminders.cold.source')">
                <B24Select v-model="sourceFilter" :items="sourceItems" class="w-44" />
              </B24FormField>
              <B24FormField :label="$t('page.reminders.cold.amountFrom')">
                <B24Input v-model.lazy="coldFilters.amount_min" type="number" class="w-28" />
              </B24FormField>
              <B24FormField :label="$t('page.reminders.cold.amountTo')">
                <B24Input v-model.lazy="coldFilters.amount_max" type="number" class="w-28" />
              </B24FormField>
              <B24FormField :label="$t('page.reminders.cold.createdFrom')">
                <B24Input v-model="coldFilters.created_from" type="date" class="w-40" />
              </B24FormField>
              <B24FormField :label="$t('page.reminders.cold.createdTo')">
                <B24Input v-model="coldFilters.created_to" type="date" class="w-40" />
              </B24FormField>
            </div>

            <div v-if="user.isAdmin && canSend" class="sticky top-0 z-10 flex flex-wrap items-center gap-3 rounded-md bg-(--ui-color-background-secondary) p-3">
              <B24Button
                size="lg"
                color="air-primary"
                :disabled="!selectedIds.length"
                :label="$t('page.reminders.cold.sendSelected', { count: selectedIds.length })"
                @click="openSend({ ids: selectedIds })"
              />
              <span class="text-sm">
                {{ selectedIds.length ? $t('page.reminders.cold.selected', { count: selectedIds.length }) : $t('page.reminders.cold.selectHint') }}
              </span>
              <B24Button
                v-if="selectedIds.length"
                color="air-tertiary"
                :label="$t('page.reminders.cold.clearSelection')"
                @click="clearSelected()"
              />
            </div>

            <div v-if="user.isAdmin" class="flex flex-wrap items-center gap-2">
              <B24Button
                v-if="coldFilters.decision === 'sent'"
                color="air-primary"
                :disabled="!selectedIds.length"
                :label="$t('page.reminders.cold.handOver', { count: selectedIds.length })"
                loading-auto
                @click="handOver()"
              />
              <B24Button
                v-if="coldFilters.decision !== 'excluded'"
                color="air-secondary"
                :disabled="!selectedIds.length"
                :label="$t('page.reminders.cold.exclude')"
                loading-auto
                @click="decide('excluded', { ids: selectedIds })"
              />
              <B24Button
                v-if="canSend"
                color="air-secondary"
                :disabled="!selectedIds.length"
                :label="$t('page.reminders.cold.later')"
                loading-auto
                @click="decide('later', { ids: selectedIds })"
              />
              <B24Button
                v-if="coldFilters.decision !== 'new' && coldFilters.decision !== 'sent'"
                color="air-secondary"
                :disabled="!selectedIds.length"
                :label="$t('page.reminders.cold.backToNew')"
                loading-auto
                @click="decide('new', { ids: selectedIds })"
              />
              <B24Button
                v-if="canSend"
                color="air-secondary"
                :disabled="!cold.total"
                :label="$t('page.reminders.cold.sendAll', { count: cold.total })"
                @click="openSend({ filters: { ...coldFilters } })"
              />
              <B24Button
                color="air-secondary-alert"
                :disabled="!selectedIds.length"
                :label="$t('page.reminders.cold.closeDeal', { count: selectedIds.length })"
                @click="isCloseOpen = true"
              />
              <B24Button color="air-tertiary" :label="$t('page.reminders.cold.scan')" loading-auto @click="scanCold" />
              <span v-if="cold.last_scan_at" class="text-(--b24ui-typography-description-color) text-xs">
                {{ $t('page.reminders.cold.lastScan', { date: formatReminderDate(cold.last_scan_at) }) }}
              </span>
            </div>

            <B24Table :columns="coldColumns" :data="cold.items" :loading="isColdLoading" :empty="coldEmptyText" class="max-w-full overscroll-x-contain" :b24ui="{ base: 'w-full table-fixed' }">
              <template #select-header>
                <B24Checkbox
                  :model-value="allSelected"
                  :disabled="!user.isAdmin || !cold.items.length"
                  @update:model-value="(checked) => toggleAll(checked === true)"
                />
              </template>
              <template #select-cell="{ row }">
                <B24Checkbox
                  :model-value="selectedIds.includes(row.original.id)"
                  :disabled="!user.isAdmin"
                  @update:model-value="(checked) => toggleSelected(row.original.id, checked === true)"
                />
              </template>
              <template #contact_name-cell="{ row }">
                <div class="flex min-w-0 flex-col">
                  <div class="truncate" :title="row.original.contact_name">
                    <B24Link @click="openContact(row.original.contact_id)">
                      {{ row.original.contact_name || `#${row.original.contact_id}` }}
                    </B24Link>
                  </div>
                  <div v-if="row.original.decision !== 'new' || row.original.note" class="flex flex-wrap items-center gap-1 pt-0.5">
                    <RemindersStateBadge :item="row.original" />
                    <span v-if="(row.original.result || row.original.note) && !isUndeliveredList" class="text-(--b24ui-typography-description-color) text-xs" :title="row.original.note">{{ row.original.result || row.original.note }}</span>
                  </div>
                </div>
              </template>
              <template #deal_title-cell="{ row }">
                <div class="truncate" :title="row.original.deal_title">
                  <B24Link @click="openDeal(row.original.deal_id)">
                    {{ row.original.deal_title || `#${row.original.deal_id}` }}
                  </B24Link>
                </div>
              </template>
              <template #deal_amount-cell="{ row }">
                <span class="tabular-nums">{{ formatAmount(row.original) }}</span>
              </template>
              <template #last_communication_at-cell="{ row }">
                {{ formatReminderDate(row.original.last_communication_at) }}
              </template>
              <template #channel-cell="{ row }">
                <RemindersChannelBadge :channel="row.original.channel" />
              </template>
              <template #result-cell="{ row }">
                <span class="whitespace-normal text-sm" :title="row.original.note">{{ (row.original.result || row.original.note).replace(/^Не доставлено:\s*/, '') || '—' }}</span>
              </template>
              <template #reply-cell="{ row }">
                <div v-if="row.original.replied_at" class="flex max-w-[320px] flex-col gap-1">
                  <span class="text-(--b24ui-typography-description-color) text-xs">{{ formatReminderDate(row.original.replied_at) }}</span>
                  <span class="whitespace-pre-wrap text-sm">{{ row.original.reply_text }}</span>
                  <span v-if="row.original.decision === 'sent'" class="text-(--b24ui-typography-description-color) text-xs">
                    {{ row.original.handed_over_at
                      ? $t('page.reminders.cold.handedOverAt', { date: formatReminderDate(row.original.handed_over_at) })
                      : $t('page.reminders.cold.notHandedOver') }}
                  </span>
                </div>
                <span v-else class="text-(--b24ui-typography-description-color) text-sm">
                  {{ row.original.sent_at ? $t('page.reminders.cold.noReply', { date: formatReminderDate(row.original.sent_at) }) : '—' }}
                </span>
              </template>
            </B24Table>

            <div v-if="coldPages > 1" class="flex items-center gap-3">
              <B24Button color="air-secondary" size="sm" :disabled="coldPage <= 1" :label="$t('page.reminders.cold.prev')" @click="coldPage -= 1" />
              <span class="text-sm">{{ coldPage }} / {{ coldPages }}</span>
              <B24Button color="air-secondary" size="sm" :disabled="coldPage >= coldPages" :label="$t('page.reminders.cold.next')" @click="coldPage += 1" />
            </div>

            <B24Modal v-model:open="isCloseOpen" :title="$t('page.reminders.cold.closeTitle', { count: closeTargets.length })">
              <template #body>
                <div class="flex flex-col gap-3 text-sm">
                  <B24Alert color="air-primary-alert" :title="$t('page.reminders.cold.closeHint')" />
                  <ul class="flex max-h-[240px] flex-col gap-1 overflow-y-auto">
                    <li v-for="item in closeTargets" :key="item.id" class="flex justify-between gap-3">
                      <span class="truncate">{{ item.contact_name || `#${item.contact_id}` }} · {{ item.deal_title || `#${item.deal_id}` }}</span>
                      <span class="shrink-0 tabular-nums">{{ formatAmount(item) }}</span>
                    </li>
                  </ul>
                  <p class="font-medium">{{ $t('page.reminders.cold.closeTotal', { amount: closeTotal }) }}</p>
                </div>
              </template>
              <template #footer>
                <B24Button color="air-primary-alert" :disabled="!closeTargets.length" :label="$t('page.reminders.cold.closeConfirm')" @click="closeDeals" />
                <B24Button color="air-secondary" :label="$t('page.reminders.cold.cancel')" @click="isCloseOpen = false" />
              </template>
            </B24Modal>

            <B24Modal v-model:open="isSendOpen" :title="sendPreview ? $t('page.reminders.cold.sendTitle', { count: sendPreview.count }) : $t('page.reminders.cold.sendLoading')">
              <template #body>
                <B24Skeleton v-if="!sendPreview" class="h-[120px] w-full" />
                <div v-else class="flex flex-col gap-3 text-sm">
                  <B24Alert
                    v-if="!sendPreview.count"
                    color="air-primary-alert"
                    :title="$t('page.reminders.cold.sendNobody')"
                    :description="$t('page.reminders.cold.sendNobodyHint')"
                  />
                  <B24Alert v-else-if="sendPreview.mode === 'test'" color="air-primary-warning" :title="$t('page.reminders.cold.sendTestHint')" />
                  <B24Alert
                    v-if="sendPreview.outside_window"
                    color="air-primary-warning"
                    :title="$t('page.reminders.cold.sendOutsideHint', { from: sendPreview.send_from, to: sendPreview.send_to })"
                  />
                  <div v-if="sendPreview.sample" class="flex flex-col gap-1">
                    <span class="text-(--b24ui-typography-description-color) text-xs">
                      {{ $t('page.reminders.cold.sendSample', { client: sendPreview.sample.contact_name }) }}
                    </span>
                    <div class="whitespace-pre-wrap rounded-md bg-(--ui-color-background-secondary) p-3">
                      {{ sendPreview.sample.text }}
                    </div>
                  </div>
                  <p v-if="sendPreview.channels.length">
                    {{ $t('page.reminders.cold.sendChannels', { channels: sendPreview.channels.map(channelTitle).join(', ') }) }}
                  </p>
                  <p v-if="sendPreview.managers.length">
                    {{ $t('page.reminders.cold.sendManagers', { managers: sendPreview.managers.join(', ') }) }}
                  </p>
                  <p v-if="sendPreview.no_channel">
                    {{ $t('page.reminders.cold.sendNoChannel', { count: sendPreview.no_channel }) }}
                  </p>
                  <p v-if="sendPreview.count > sendPreview.daily_left">
                    {{ $t('page.reminders.cold.sendLimit', { left: sendPreview.daily_left, limit: sendPreview.daily_limit, date: formatDay(sendPreview.finish_date) }) }}
                  </p>
                  <p v-if="sendPreview.delay_seconds">
                    {{ $t('page.reminders.cold.sendDelay', { minutes: Math.round(sendPreview.delay_seconds / 60) }) }}
                  </p>
                </div>
              </template>
              <template #footer>
                <B24Button color="air-primary" :disabled="!sendPreview?.count" :label="$t('page.reminders.cold.sendConfirm')" @click="confirmSend" />
                <B24Button color="air-secondary" :label="$t('page.reminders.cold.cancel')" @click="isSendOpen = false" />
              </template>
            </B24Modal>
          </div>
        </template>

        <template #log>
          <div class="flex flex-col gap-4 pt-2">
            <div class="flex flex-wrap items-center gap-3">
              <B24Select v-model="statusFilter" :items="statusFilterItems" class="w-56" />
              <B24Button color="air-secondary" :label="$t('page.reminders.log.refresh')" loading-auto @click="loadLogs" />
            </div>

            <B24Table :columns="columns" :data="logs" :loading="isLogLoading" :empty="$t('page.reminders.log.empty')" class="max-w-full overscroll-x-contain">
              <template #created_at-cell="{ row }">
                {{ formatReminderDate(row.original.created_at) }}
              </template>
              <template #contact_name-cell="{ row }">
                <B24Link @click="openContact(row.original.contact_id)">
                  {{ row.original.contact_name || `#${row.original.contact_id}` }}
                </B24Link>
              </template>
              <template #last_communication_at-cell="{ row }">
                {{ formatReminderDate(row.original.last_communication_at) }}
              </template>
              <template #channel-cell="{ row }">
                <RemindersChannelBadge v-if="row.original.channel" :channel="row.original.channel" />
                <span v-else>—</span>
              </template>
              <template #status-cell="{ row }">
                <div class="flex flex-col gap-1">
                  <B24Badge :label="$t(`page.reminders.status.${row.original.status}`)" :color="statusColor[row.original.status]" />
                  <span v-if="row.original.result" class="text-sm" :title="row.original.reason">{{ row.original.result }}</span>
                  <span v-if="row.original.reason && !row.original.result" class="text-(--b24ui-typography-description-color) text-xs">{{ row.original.reason }}</span>
                </div>
              </template>
              <template #text-cell="{ row }">
                <div class="max-w-[420px] whitespace-pre-wrap text-sm">
                  {{ row.original.text || '—' }}
                </div>
              </template>
            </B24Table>
          </div>
        </template>

        <template #settings>
          <div v-if="settings" class="flex flex-col gap-5 pt-2 max-w-[720px]">
            <B24Alert
              v-if="!user.isAdmin"
              color="air-secondary-accent"
              :title="$t('page.reminders.settings.adminOnly')"
            />

            <B24FormField :label="$t('page.reminders.settings.days')" :description="$t('page.reminders.settings.daysHint')">
              <B24InputNumber v-model="settings.days_without_contact" :min="0" :max="365" :disabled="!user.isAdmin" class="w-40" />
            </B24FormField>

            <B24FormField :label="$t('page.reminders.settings.companyName')" :description="$t('page.reminders.settings.companyNameHint')">
              <B24Input v-model="settings.company_name" :disabled="!user.isAdmin" class="w-full" />
            </B24FormField>

            <B24FormField :label="$t('page.reminders.settings.template')" :description="$t('page.reminders.settings.templateHint', { list: settings.placeholders.join(', ') })">
              <B24Textarea v-model="settings.template" :rows="5" autoresize :disabled="!user.isAdmin" class="w-full" />
            </B24FormField>

            <B24FormField :label="$t('page.reminders.settings.todoTitle')" :description="$t('page.reminders.settings.todoTitleHint')">
              <B24Input v-model="settings.todo_title" :disabled="!user.isAdmin" class="w-full" />
            </B24FormField>

            <B24FormField :label="$t('page.reminders.settings.lines')" :description="$t('page.reminders.settings.linesHint')">
              <div class="flex flex-col gap-2">
                <B24Checkbox
                  v-for="line in settings.lines"
                  :key="line.id"
                  :label="line.name"
                  :model-value="settings.allowed_lines.includes(line.id)"
                  :disabled="!user.isAdmin"
                  @update:model-value="(checked) => toggleLine(line.id, checked === true)"
                />
              </div>
            </B24FormField>

            <B24FormField :label="$t('page.reminders.settings.workStages')" :description="$t('page.reminders.settings.workStagesHint')">
              <div class="flex flex-col gap-3">
                <div v-for="pipeline in settings.pipelines" :key="pipeline.id" class="flex flex-col gap-2">
                  <span class="font-medium">{{ pipeline.name }}</span>
                  <B24Checkbox
                    v-for="stage in pipeline.stages"
                    :key="stage.id"
                    :label="stage.name"
                    :model-value="settings.work_stages.includes(stage.id)"
                    :disabled="!user.isAdmin"
                    @update:model-value="(checked) => toggleWorkStage(stage.id, checked === true)"
                  />
                </div>
              </div>
            </B24FormField>

            <B24FormField :label="$t('page.reminders.settings.processStages')" :description="$t('page.reminders.settings.processStagesHint')">
              <B24Skeleton v-if="processPipelines === null" class="h-[80px] w-full" />
              <div v-else class="flex flex-col gap-3">
                <div v-for="process in processPipelines" :key="process.id" class="flex flex-col gap-2">
                  <span class="font-medium">{{ process.title }}</span>
                  <div v-for="category in process.categories" :key="category.id" class="flex flex-col gap-1 pl-3">
                    <span v-if="process.categories.length > 1" class="text-(--b24ui-typography-description-color) text-xs">{{ category.name }}</span>
                    <B24Checkbox
                      v-for="stage in category.stages"
                      :key="stage.id"
                      :label="stage.name"
                      :model-value="settings.process_stages.includes(stage.id)"
                      :disabled="!user.isAdmin"
                      @update:model-value="(checked) => toggleProcessStage(stage.id, checked === true)"
                    />
                  </div>
                </div>
              </div>
            </B24FormField>

            <B24FormField v-if="settings.smart_processes.length" :label="$t('page.reminders.settings.busyProcesses')" :description="$t('page.reminders.settings.busyProcessesHint')">
              <div class="flex flex-col gap-2">
                <B24Checkbox
                  v-for="process in settings.smart_processes"
                  :key="process.id"
                  :label="process.title"
                  :model-value="settings.busy_smart_processes.includes(process.id)"
                  :disabled="!user.isAdmin"
                  @update:model-value="(checked) => toggleBusyProcess(process.id, checked === true)"
                />
              </div>
            </B24FormField>

            <B24FormField :label="$t('page.reminders.settings.autoNew')" :description="$t('page.reminders.settings.autoNewHint')">
              <B24Checkbox v-model="settings.auto_new" :label="$t('page.reminders.settings.autoNewLabel')" :disabled="!user.isAdmin" />
            </B24FormField>

            <B24FormField :label="$t('page.reminders.settings.closeOnRefusal')" :description="$t('page.reminders.settings.closeOnRefusalHint')">
              <B24Checkbox v-model="settings.close_on_refusal" :label="$t('page.reminders.settings.closeOnRefusalLabel')" :disabled="!user.isAdmin" />
            </B24FormField>

            <B24FormField :label="$t('page.reminders.settings.mode')">
              <B24RadioGroup v-model="settings.mode" :items="modeItems" :disabled="!user.isAdmin" />
            </B24FormField>

            <div class="flex flex-wrap gap-5">
              <B24FormField :label="$t('page.reminders.settings.dailyLimit')" :description="$t('page.reminders.settings.dailyLimitHint')">
                <B24InputNumber v-model="settings.daily_limit" :min="1" :max="500" :disabled="!user.isAdmin" class="w-40" />
              </B24FormField>

              <B24FormField :label="$t('page.reminders.settings.whatsappLimit')" :description="$t('page.reminders.settings.whatsappLimitHint')">
                <B24InputNumber v-model="settings.whatsapp_daily_limit" :min="0" :max="settings.daily_limit" :disabled="!user.isAdmin" class="w-40" />
              </B24FormField>

              <B24FormField :label="$t('page.reminders.settings.runTime')" :description="$t('page.reminders.settings.runTimeHint', { tz: settings.timezone })">
                <B24Input v-model="settings.run_time" type="time" :disabled="!user.isAdmin" class="w-40" />
              </B24FormField>
            </div>

            <B24FormField :label="$t('page.reminders.settings.replyHandling')">
              <B24RadioGroup v-model="settings.reply_handling" :items="replyHandlingItems" :disabled="!user.isAdmin" />
            </B24FormField>

            <B24FormField :label="$t('page.reminders.settings.sendWindow')" :description="$t('page.reminders.settings.sendWindowHint', { tz: settings.timezone })">
              <div class="flex flex-wrap items-center gap-3">
                <B24Input v-model="settings.send_from" type="time" :disabled="!user.isAdmin" class="w-32" />
                <span>—</span>
                <B24Input v-model="settings.send_to" type="time" :disabled="!user.isAdmin" class="w-32" />
                <B24Checkbox v-model="settings.send_weekends" :label="$t('page.reminders.settings.sendWeekends')" :disabled="!user.isAdmin" />
              </div>
            </B24FormField>

            <div v-if="user.isAdmin">
              <B24Button color="air-primary" :label="$t('page.reminders.settings.save')" loading-auto @click="saveSettings" />
            </div>
          </div>
        </template>
      </B24Tabs>
    </template>
  </B24DashboardPanel>
</template>
