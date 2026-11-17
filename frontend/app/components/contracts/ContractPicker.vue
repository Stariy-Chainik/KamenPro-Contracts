<script setup lang="ts">
import type { ContractList, ContractListItem } from '~/utils/contracts'
import { cardIdentifier } from '~/utils/contracts'

const props = defineProps<{ disabled: boolean, selectedId?: number }>()
const emit = defineEmits<{ open: [id: number], snapshot: [] }>()
const { t } = useI18n()
const api = useApiStore()
const live = ref(false)
const initializing = ref(true)
const listing = ref(false)
const error = ref('')
const lookup = ref('')
const items = ref<ContractListItem[]>([])
const nextBefore = ref<number | null>(null)
const identifier = computed(() => cardIdentifier(lookup.value))
const columns = computed(() => [
  { accessorKey: 'id', header: t('contracts.picker.id') },
  { accessorKey: 'title', header: t('contracts.picker.card') },
  { accessorKey: 'material', header: t('contracts.materialFromCard') },
  { id: 'action', header: t('contracts.picker.action') }
])
async function refresh(append = false) {
  if (listing.value || props.disabled) return
  listing.value = true
  error.value = ''
  if (!append) { items.value = []; nextBefore.value = null }
  try {
    const page = await api.localContractCall<ContractList>('cards' + (append && nextBefore.value ? `?before=${nextBefore.value}` : ''))
    const previous = append ? items.value : []
    items.value = [...previous, ...page.items.filter(item => !previous.some(old => old.id === item.id))]
    nextBefore.value = page.next_before
  } catch {
    error.value = t('contracts.picker.listError')
  } finally {
    listing.value = false
  }
}
onMounted(async () => {
  try {
    const status = await api.localContractCall<{ live: boolean }>('status')
    live.value = status.live
    if (live.value) await refresh()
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
      <p class="mt-1 text-sm">{{ t('contracts.picker.description') }}</p>
    </template>
    <B24Skeleton v-if="initializing && !live" class="h-24" />
    <template v-else-if="live">
      <div class="flex flex-col gap-3 sm:flex-row sm:items-end">
        <B24FormField :label="t('contracts.cardId')" :help="t('contracts.picker.idHelp')" class="flex-1">
          <B24Input v-model="lookup" inputmode="numeric" :placeholder="t('contracts.picker.idPlaceholder')" :disabled="disabled" class="w-full" @keydown.enter="identifier && !disabled && emit('open', identifier)" />
        </B24FormField>
        <B24Button :label="t('contracts.picker.openById')" :disabled="disabled || !identifier" :loading="disabled" @click="identifier && emit('open', identifier)" />
      </div>
      <div class="mt-7 flex flex-wrap items-center justify-between gap-3">
        <h3 class="font-semibold">{{ t('contracts.picker.stage') }}</h3>
        <B24Button :label="t('contracts.picker.refresh')" color="air-secondary" :loading="listing" :disabled="disabled || listing" @click="refresh()" />
      </div>
      <p class="mt-2 mb-4 text-sm">{{ t('contracts.picker.oneAtTime') }}</p>
      <B24Alert v-if="error" :title="error" color="air-primary-alert" class="mb-4" />
      <div class="space-y-4 sm:hidden">
        <B24Skeleton v-if="listing && !items.length" class="h-24" />
        <p v-else-if="!items.length" class="text-sm">{{ t(error ? 'contracts.picker.unavailable' : 'contracts.picker.empty') }}</p>
        <div v-for="item in items" :key="item.id" class="border-b border-current/10 pb-4">
          <p class="font-semibold">{{ t('contracts.picker.record', { id: item.id }) }}</p>
          <p class="mt-1 break-words">{{ item.title || t('contracts.picker.untitled') }}</p>
          <p class="mt-1 text-sm">{{ t('contracts.picker.contractNumber', { number: item.number || t('contracts.empty') }) }} · {{ item.material || t('contracts.unavailable') }}</p>
          <B24Button :label="t('contracts.picker.prepare')" :aria-label="t('contracts.picker.prepareCard', { id: item.id })" color="air-secondary" :disabled="disabled" class="mt-3" @click="emit('open', item.id)" />
        </div>
      </div>
      <div class="hidden overflow-x-auto sm:block">
        <B24Table :data="items" :columns="columns" :loading="listing" :empty="t(listing ? 'contracts.picker.listLoading' : error ? 'contracts.picker.unavailable' : 'contracts.picker.empty')">
          <template #title-cell="{ row }">
            <p class="max-w-sm whitespace-normal font-medium">{{ row.original.title || t('contracts.picker.untitled') }}</p>
            <p class="mt-1 text-sm">{{ t('contracts.picker.contractNumber', { number: row.original.number || t('contracts.empty') }) }}</p>
          </template>
          <template #material-cell="{ row }">{{ row.original.material || t('contracts.unavailable') }}</template>
          <template #action-cell="{ row }">
            <B24Button :label="t(selectedId === row.original.id ? 'contracts.picker.reopen' : 'contracts.picker.prepare')" :aria-label="t('contracts.picker.prepareCard', { id: row.original.id })" color="air-secondary" :disabled="disabled" @click="emit('open', row.original.id)" />
          </template>
        </B24Table>
      </div>
      <B24Button v-if="nextBefore" :label="t('contracts.picker.more')" color="air-secondary" class="mt-4" :loading="listing" :disabled="disabled || listing" @click="refresh(true)" />
    </template>
    <template v-else>
      <B24Alert :title="error || t('contracts.picker.offline')" color="air-secondary" class="mb-4" />
      <B24Button :label="t('contracts.picker.snapshot')" :disabled="disabled" @click="emit('snapshot')" />
    </template>
  </B24Card>
</template>
