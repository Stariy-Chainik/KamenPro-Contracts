<script setup lang="ts">
import { readContractHandoff, type ContractHandoff } from '~/utils/contractHandoff'
import type { ContractList, ContractListItem } from '~/utils/contracts'

const props = defineProps<{ mode: 'local' | 'portal', disabled: boolean, embedded?: boolean }>()
const emit = defineEmits<{ open: [ids: number[]], snapshot: [] }>()
const { t } = useI18n()
const api = useApiStore()
const live = ref(false)
const initializing = ref(true)
const listing = ref(false)
const error = ref('')
const items = ref<ContractListItem[]>([])
const nextBefore = ref<number | null>(null)
const checked = ref<number[]>([])
function toggle(id: number, value: boolean | 'indeterminate') {
  checked.value = checked.value.filter(previous => previous !== id)
  if (value === true) checked.value.push(id)
}
const handoffError = ref(false)
const handoffNotice = ref('')
const columns = computed(() => [
  { accessorKey: 'id', header: t('contracts.picker.id') },
  { accessorKey: 'title', header: t('contracts.picker.card') },
  { accessorKey: 'material', header: t('contracts.materialFromCard') },
  { accessorKey: 'customer_status', header: t('contracts.picker.customerStatus') },
  { id: 'select', header: t('contracts.picker.select') }
])
let loadedPages = 0
async function refresh(append = false) {
  if (listing.value || props.disabled) return
  listing.value = true
  error.value = ''
  try {
    let before = append ? nextBefore.value : null
    const fresh = append ? [...items.value] : []
    let pages = 0
    do {
      const page: ContractList = props.mode === 'portal'
        ? await api.listContractCards(before ?? undefined)
        : await api.localContractCall<ContractList>('cards' + (before ? `?before=${before}` : ''))
      fresh.push(...page.items.filter(item => !fresh.some(old => old.id === item.id)))
      if (before && page.next_before && page.next_before >= before) throw new Error('Invalid list cursor')
      before = page.next_before
      pages++
    } while (!append && before && pages < loadedPages)
    const firstLoad = loadedPages === 0
    loadedPages = append ? loadedPages + pages : pages
    items.value = fresh
    nextBefore.value = before
    checked.value = checked.value.filter(id => fresh.some(item => item.id === id))
    if (firstLoad && !before && fresh.length === 1) checked.value = [fresh[0]!.id]
  } catch {
    items.value = []
    checked.value = []
    nextBefore.value = null
    loadedPages = 0
    error.value = t('contracts.picker.listError')
  } finally {
    listing.value = false
  }
}
let timer: ReturnType<typeof setInterval> | undefined
function refreshVisible() {
  if (live.value && !initializing.value && document.visibilityState === 'visible') void refresh()
}
onMounted(() => {
  timer = setInterval(refreshVisible, 60000)
  document.addEventListener('visibilitychange', refreshVisible)
})
onBeforeUnmount(() => {
  clearInterval(timer)
  document.removeEventListener('visibilitychange', refreshVisible)
})
onMounted(async () => {
  try {
    if (props.mode === 'portal') {
      live.value = true
      await refresh()
      return
    }
    let handoff: ContractHandoff | null = null
    if (window.location.hash) {
      const fragment = window.location.hash
      window.history.replaceState(window.history.state, '', window.location.pathname + window.location.search)
      handoffError.value = true
      handoff = readContractHandoff(fragment)
    }
    const status = await api.localContractCall<{ live: boolean, portal: string, employee: number }>('status')
    if (handoff && (!status.live || handoff.portal !== status.portal || handoff.employee !== status.employee)) return
    handoffError.value = false
    live.value = status.live
    if (!live.value) return
    await refresh()
    if (handoff) {
      // Reconcile the selection with this employee's current stage listing.
      const lowest = Math.min(...handoff.cards)
      while (!error.value && nextBefore.value && nextBefore.value > lowest) {
        const previous = nextBefore.value
        await refresh(true)
        if (nextBefore.value && nextBefore.value >= previous) break
      }
      const available = new Set(items.value.map(item => item.id))
      checked.value = handoff.cards.filter(id => available.has(id))
      if (props.embedded && checked.value.length === handoff.cards.length) {
        emit('open', [...checked.value])
      } else {
        handoffNotice.value = t('contracts.picker.received', { count: checked.value.length, total: handoff.cards.length })
      }
    }
  } catch {
    error.value = t('contracts.picker.connectionError')
  } finally {
    initializing.value = false
  }
})
</script>

<template>
  <B24Card class="min-w-0">
    <template #header>
      <h2 class="text-lg font-semibold">{{ t('contracts.picker.title') }}</h2>
    </template>
    <B24Skeleton v-if="initializing && !live" class="h-24" />
    <B24Alert v-else-if="handoffError" :title="t('contracts.picker.handoffError')" color="air-primary-alert" />
    <template v-else-if="live">
      <div class="flex flex-wrap items-center justify-between gap-3">
        <h3 class="font-semibold">{{ t('contracts.picker.stage') }}</h3>
        <B24Button :label="t('contracts.picker.refresh')" color="air-secondary" :loading="listing" :disabled="disabled || listing" @click="refresh()" />
      </div>
      <p class="mt-2 mb-4 text-sm">{{ t(mode === 'portal' ? 'contracts.picker.portalHelp' : 'contracts.picker.oneAtTime') }}</p>
      <B24Alert v-if="handoffNotice" :title="handoffNotice" class="mb-4" />
      <B24Alert v-if="error" :title="error" color="air-primary-alert" class="mb-4" />
      <div class="space-y-4 sm:hidden">
        <B24Skeleton v-if="listing && !items.length" class="h-24" />
        <p v-else-if="!items.length" class="text-sm">{{ t(error ? 'contracts.picker.unavailable' : 'contracts.picker.empty') }}</p>
        <div v-for="item in items" :key="item.id" class="border-b border-current/10 pb-4">
          <p class="font-semibold">{{ t('contracts.picker.record', { id: item.id }) }}</p>
          <p class="mt-1 break-words">{{ item.title || t('contracts.picker.untitled') }}</p>
          <p class="mt-1 text-sm">{{ t('contracts.picker.contractNumber', { number: item.number || t('contracts.empty') }) }} · {{ item.material || t('contracts.unavailable') }}</p>
          <p class="mt-1 text-sm">{{ t('contracts.picker.customerStatus') }} · {{ t(`contracts.picker.status.${item.customer_status || 'unavailable'}`) }}</p>
          <B24Checkbox :model-value="checked.includes(item.id)" :label="t('contracts.picker.selectCard', { id: item.id })" :disabled="disabled || listing" class="mt-3" @update:model-value="toggle(item.id, $event)" />
        </div>
      </div>
      <div class="hidden overflow-x-auto sm:block">
        <B24Table :data="items" :columns="columns" :loading="listing" :empty="t(listing ? 'contracts.picker.listLoading' : error ? 'contracts.picker.unavailable' : 'contracts.picker.empty')">
          <template #title-cell="{ row }">
            <p class="max-w-sm whitespace-normal font-medium">{{ row.original.title || t('contracts.picker.untitled') }}</p>
            <p class="mt-1 text-sm">{{ t('contracts.picker.contractNumber', { number: row.original.number || t('contracts.empty') }) }}</p>
          </template>
          <template #material-cell="{ row }">{{ row.original.material || t('contracts.unavailable') }}</template>
          <template #customer_status-cell="{ row }"><span class="whitespace-normal">{{ t(`contracts.picker.status.${row.original.customer_status || 'unavailable'}`) }}</span></template>
          <template #select-cell="{ row }">
            <B24Checkbox :model-value="checked.includes(row.original.id)" :aria-label="t('contracts.picker.selectCard', { id: row.original.id })" :disabled="disabled || listing" @update:model-value="toggle(row.original.id, $event)" />
          </template>
        </B24Table>
      </div>
      <B24Button v-if="nextBefore" :label="t('contracts.picker.more')" color="air-secondary" class="mt-4" :loading="listing" :disabled="disabled || listing" @click="refresh(true)" />
      <B24Button :label="t(mode === 'portal' ? 'contracts.picker.openInline' : 'contracts.picker.prepareSelected', { count: checked.length })" :disabled="disabled || listing || !checked.length" color="air-primary" class="mt-4" @click="emit('open', [...checked])" />
    </template>
    <template v-else>
      <B24Alert :title="error || t('contracts.picker.offline')" color="air-secondary" class="mb-4" />
      <B24Button :label="t('contracts.picker.snapshot')" :disabled="disabled" @click="emit('snapshot')" />
    </template>
  </B24Card>
</template>
