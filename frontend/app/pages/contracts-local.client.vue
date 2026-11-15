<script setup lang="ts">
import type { Attachment, ContractCard } from '~/utils/contracts'
import { paymentAmounts } from '~/utils/contracts'

definePageMeta({ layout: 'clear' })
const { t, setLocale } = useI18n()
const { processErrorGlobal } = useAppInit('LocalContracts')
const api = useApiStore()
const config = useRuntimeConfig()
const loaded = ref(false)
const busy = ref(false)
const error = ref('')
const download = ref('')
const card = ref<ContractCard>()
const attachments = ref<(Attachment & { included: boolean })[]>([])
const confirmed = ref(false)
const templateConfirmed = ref(false)
const template = ref('')
const product = ref('')
const selectedScheme = ref('')
const form = reactive({
  variant: '1', number: '', date: '', customer: '', phone: '', email: '',
  address: '', amount: '', scheme: '', method: '', min_days: 12, max_days: 19,
  passport: '', issued_by: '', issued_date: '', registration: ''
})
const fields = ['number', 'date', 'customer', 'phone', 'email', 'address', 'amount', 'passport', 'issued_by', 'issued_date', 'registration'] as const
const mandatory = fields.filter(key => key !== 'email')
const totals = computed(() => paymentAmounts(form.amount, form.scheme))
const canGenerate = computed(() => loaded.value && template.value && templateConfirmed.value
  && confirmed.value && mandatory.every(key => form[key].trim()) && totals.value.length === 3
  && product.value && (product.value !== 'window' || selectedScheme.value)
  && attachments.value.some(item => item.included))
const schemeItems = computed(() => [
  ...(card.value?.attachments.filter(item => item.role === 'scheme') ?? []),
  ...(card.value?.schemes ?? [])
].map(item => ({ label: item.name, value: item.id })))
const choices = computed(() => ({
  variants: ['1', '2'].map(value => ({ label: t(`contracts.variant${value}`), value })),
  products: [{ label: t('contracts.window'), value: 'window' }, { label: t('contracts.other'), value: 'other' }],
  templates: [{ label: t('contracts.preliminaryAcrylic'), value: 'preliminary-acrylic' }],
  payments: ['70/30', '80/20', '50/20/30', '100'],
  methods: ['online', 'cash', 'bank'].map(value => ({ label: t(`contracts.${value}`), value }))
}))
watch(form, () => { confirmed.value = false; clearDownload() })
watch([template, () => form.variant], () => { templateConfirmed.value = false; clearDownload() })
watch([product, selectedScheme], () => {
  attachments.value = attachments.value.filter(item => item.role !== 'scheme')
  if (product.value === 'window' && selectedScheme.value) {
    const chosen = [...(card.value?.attachments ?? []), ...(card.value?.schemes ?? [])].find(item => item.id === selectedScheme.value)
    if (chosen) attachments.value.push({ ...chosen, included: true, role: 'scheme' })
  }
  confirmed.value = false
  clearDownload()
})
function clearDownload() {
  if (download.value) URL.revokeObjectURL(download.value)
  download.value = ''
}
function move(index: number, direction: number) {
  const other = index + direction
  if (other < 0 || other >= attachments.value.length) return
  const item = attachments.value.splice(index, 1)[0]!
  attachments.value.splice(other, 0, item)
  confirmed.value = false
  clearDownload()
}
function changeIncluded() {
  confirmed.value = false
  clearDownload()
}
async function uploadExecutive(event: Event) {
  const file = (event.target as HTMLInputElement).files?.[0]
  if (!file || file.size > 10_000_000) { error.value = t('contracts.fileError'); return }
  busy.value = true
  try {
    const dataUrl = await new Promise<string>((resolve, reject) => {
      const reader = new FileReader()
      reader.onload = () => resolve(String(reader.result))
      reader.onerror = reject
      reader.readAsDataURL(file)
    })
    const item = await api.localContractCall<Attachment>('executive', { name: file.name, data: dataUrl.split(',')[1] })
    item.preview = URL.createObjectURL(file)
    attachments.value.push({ ...item, included: true })
    confirmed.value = false
    clearDownload()
    error.value = ''
  } catch { error.value = t('contracts.fileError') } finally { busy.value = false }
}
async function generate() {
  if (!canGenerate.value || busy.value) return
  busy.value = true
  error.value = ''
  clearDownload()
  try {
    const blob = await api.localContractCall<Blob>('generate', {
      ...form, template: template.value, template_confirmed: templateConfirmed.value,
      product: product.value, scheme_id: selectedScheme.value,
      attachment_ids: attachments.value.filter(item => item.included).map(item => item.id),
      attachments_confirmed: confirmed.value
    })
    // Manually entered passport fields are not retained after successful generation.
    form.passport = ''
    form.issued_by = ''
    form.issued_date = ''
    form.registration = ''
    await nextTick()
    download.value = URL.createObjectURL(blob)
  } catch {
    error.value = t('contracts.failed')
  } finally {
    busy.value = false
  }
}
onMounted(async () => {
  if (!import.meta.dev || String(config.public.contractPrototype) !== '1') {
    processErrorGlobal(new Error('Local prototype is disabled'))
    return
  }
  await setLocale('ru')
  try {
    card.value = await api.localContractCall<ContractCard>('card')
    for (const key of ['number', 'customer', 'phone', 'email', 'address', 'amount', 'scheme', 'method', 'min_days', 'max_days'] as const) {
      Object.assign(form, { [key]: card.value[key] })
    }
    // A fresh session starts without an assumed product or selected contract kind.
    const all = [...card.value.attachments, ...card.value.schemes]
    for (const item of all) {
      item.preview = URL.createObjectURL(await api.localContractCall<Blob>(`assets/${item.id}`))
    }
    attachments.value = card.value.attachments.filter(item => item.role !== 'scheme').map(item => ({ ...item, included: true }))
    loaded.value = true
  } catch {
    error.value = t('contracts.loadFailed')
  }
})
onUnmounted(() => {
  clearDownload()
  for (const item of [...(card.value?.attachments ?? []), ...(card.value?.schemes ?? [])]) {
    if (item.preview) URL.revokeObjectURL(item.preview)
  }
})
</script>

<template>
  <B24DashboardPanel id="local-contracts" :b24ui="{ body: 'p-5 overflow-y-auto' }">
    <template #header>
      <B24DashboardNavbar :title="t('contracts.title')" />
    </template>
    <template #body>
      <div class="mx-auto max-w-5xl space-y-5 pb-12">
        <B24Alert color="air-primary" :title="t('contracts.localTitle')" :description="t('contracts.localDescription')" />
        <B24Alert v-if="error" color="air-primary-alert" :title="error" />
        <B24Skeleton v-if="!loaded && !error" class="h-72" />
        <template v-if="loaded">
          <B24Card>
            <template #header><h2 class="text-lg font-semibold">{{ t('contracts.source', { id: card?.source_id }) }}</h2></template>
            <p class="mb-4 text-sm">{{ t('contracts.sourceNote') }}</p>
            <div class="grid gap-4 md:grid-cols-2">
              <B24FormField :label="t('contracts.variant')"><B24Select v-model="form.variant" :items="choices.variants" class="w-full" /></B24FormField>
              <B24FormField :label="t('contracts.product')" required><B24Select v-model="product" :items="choices.products" :placeholder="t('contracts.choose')" class="w-full" /></B24FormField>
              <B24FormField :label="t('contracts.template')" :help="t('contracts.recommendation', { material: card?.material })" required>
                <B24Select v-model="template" :items="choices.templates" :placeholder="t('contracts.choose')" class="w-full" />
              </B24FormField>
              <B24Checkbox v-model="templateConfirmed" :label="t('contracts.templateApproved')" class="self-center" />
            </div>
          </B24Card>
          <B24Card>
            <template #header><h2 class="text-lg font-semibold">{{ t('contracts.data') }}</h2></template>
            <div class="grid gap-4 md:grid-cols-2">
              <B24FormField v-for="key in fields" :key="key" :label="t(`contracts.fields.${key}`)" :required="key !== 'email'">
                <B24Input v-model="form[key]" :type="key === 'date' || key === 'issued_date' ? 'date' : 'text'" :autocomplete="key.startsWith('issued') || key === 'passport' || key === 'registration' ? 'off' : undefined" class="w-full" />
              </B24FormField>
              <B24FormField :label="t('contracts.minDays')"><B24InputNumber v-model="form.min_days" :min="1" :max="365" /></B24FormField>
              <B24FormField :label="t('contracts.maxDays')" :help="t('contracts.maxDaysHelp')"><B24InputNumber v-model="form.max_days" :min="form.min_days" :max="365" /></B24FormField>
            </div>
          </B24Card>
          <B24Card>
            <template #header><h2 class="text-lg font-semibold">{{ t('contracts.payment') }}</h2></template>
            <p class="mb-4 text-sm">{{ t('contracts.paymentSource', { value: card?.payment_terms || t('contracts.empty'), amount: card?.prepayment_amount || t('contracts.empty') }) }}</p>
            <div class="grid gap-4 md:grid-cols-2">
              <B24FormField :label="t('contracts.paymentSchedule')"><B24Select v-model="form.scheme" :items="choices.payments" class="w-full" /></B24FormField>
              <B24FormField :label="t('contracts.method')"><B24Select v-model="form.method" :items="choices.methods" class="w-full" /></B24FormField>
            </div>
            <div class="mt-4 grid grid-cols-3 gap-3">
              <div v-for="(amount, index) in totals" :key="index" class="rounded-lg bg-gray-50 p-3">
                <p class="text-sm">{{ t(`contracts.stage${index}`) }}</p><p class="font-semibold">{{ amount }} ₽</p>
              </div>
            </div>
          </B24Card>
          <B24Card v-if="product === 'window'">
            <template #header><h2 class="text-lg font-semibold">{{ t('contracts.baseScheme') }}</h2></template>
            <B24FormField :label="t('contracts.baseScheme')" :help="t('contracts.schemeHelp')" required>
              <B24Select v-model="selectedScheme" :items="schemeItems" :placeholder="t('contracts.choose')" class="w-full" />
            </B24FormField>
            <div class="mt-4 grid grid-cols-2 gap-3 md:grid-cols-3">
              <B24Card v-for="item in card?.schemes" :key="item.id">
                <img :src="item.preview" :alt="item.name" class="h-28 w-full object-contain">
                <p class="my-2 text-xs">{{ item.name }}</p>
                <B24Button :label="t('contracts.selectScheme')" color="air-secondary" @click="selectedScheme = item.id" />
              </B24Card>
            </div>
          </B24Card>
          <B24Card>
            <template #header><h2 class="text-lg font-semibold">{{ t('contracts.attachments') }}</h2></template>
            <p class="mb-4 text-sm">{{ t('contracts.attachmentHelp') }}</p>
            <B24Alert v-if="!attachments.some(item => item.included && item.role === 'executive')" :title="t('contracts.executiveMissing')" color="air-secondary" class="mb-4" />
            <B24FormField :label="t('contracts.uploadExecutive')" :help="t('contracts.uploadHelp')" class="mb-4">
              <B24Input type="file" accept="image/jpeg,image/png" :disabled="busy" @change="uploadExecutive" />
            </B24FormField>
            <div class="grid gap-3 md:grid-cols-2">
              <div v-for="(item, index) in attachments" :key="item.id" class="rounded-lg border border-gray-200 p-3">
                <img :src="item.preview" :alt="item.name" class="h-40 w-full object-contain">
                <p class="my-2 break-all text-sm">{{ index + 1 }}. {{ item.name }}</p>
                <div class="flex flex-wrap items-center gap-2">
                  <B24Checkbox v-model="item.included" :label="t('contracts.include')" :disabled="item.role === 'scheme'" @update:model-value="changeIncluded" />
                  <B24Button :label="t('contracts.up')" :disabled="index === 0" color="air-secondary" size="xs" @click="move(index, -1)" />
                  <B24Button :label="t('contracts.down')" :disabled="index === attachments.length - 1" color="air-secondary" size="xs" @click="move(index, 1)" />
                </div>
              </div>
            </div>
            <B24Checkbox v-model="confirmed" :label="t('contracts.orderApproved')" class="mt-5" />
          </B24Card>
          <B24Alert :title="t('contracts.retained')" :description="t('contracts.reviewNote')" color="air-secondary" />
          <div class="flex flex-wrap items-center gap-4">
            <B24Button :label="t('contracts.generate')" :disabled="!canGenerate" :loading="busy" @click="generate" />
            <B24Button v-if="download" :to="download" download="Договор.zip" :label="t('contracts.download')" color="air-primary-success" />
            <p v-else class="text-sm">{{ t('contracts.requiredNote') }}</p>
          </div>
        </template>
      </div>
    </template>
  </B24DashboardPanel>
</template>
