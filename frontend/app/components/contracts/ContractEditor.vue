<script setup lang="ts">
import ContractPicker from './ContractPicker.vue'
import type { Attachment, ContractCard, ContractForm, CustomerDetails } from '~/utils/contracts'
import { balanceLabelKey, cardIdentifier, companyFields, contractErrorKey, contractIssues, paymentAmounts, paymentTemplates, reconcileAttachments } from '~/utils/contracts'

const props = withDefaults(defineProps<{ mode?: 'local' | 'portal', embedded?: boolean }>(), { mode: 'local' })

const lookupId = ref('')
const initializing = ref(true)
const retrieving = ref(false)
const { t, setLocale } = useI18n()
const { processErrorGlobal } = useAppInit('Contracts')
const api = useApiStore()
const config = useRuntimeConfig()
const loaded = ref(false)
const busy = ref(false)
const error = ref('')
const download = ref('')
const card = ref<ContractCard>()
const pickerVisible = ref(true)
const queue = ref<number[]>([])
const downloaded = ref(false)
const queueIndex = computed(() => card.value ? queue.value.indexOf(card.value.source_id) : -1)
const nextCard = computed(() => queueIndex.value >= 0 ? queue.value[queueIndex.value + 1] : undefined)
const readAt = computed(() => card.value?.read_at
  ? new Intl.DateTimeFormat('ru-RU', { dateStyle: 'short', timeStyle: 'short', timeZone: 'Europe/Moscow' }).format(new Date(card.value.read_at)) : '')
const attachments = ref<(Attachment & { included: boolean })[]>([])
const confirmed = ref(false)
const templateConfirmed = ref(false)
const template = ref('')
const termsLabel = ref('')
const methodLabel = ref('')
const product = ref('')
const selectedScheme = ref('')
const form = reactive<ContractForm>({
  variant: '1', number: '', date: '', customer: '', phone: '', email: '',
  amount: '', scheme: '', method: '', min_days: 12, max_days: 19,
  passport: '', issued_by: '', issued_date: '', registration: '', pickup_recipient: '', pickup_delegate: '',
  company_name: '', company_ogrn: '', company_inn: '', company_kpp: '', company_address: '',
  company_director: '', company_director_genitive: '', company_bank: '', company_account: '', company_bik: '', company_corr_account: ''
})
const allFields = ['number', 'date', 'customer', 'phone', 'email', 'amount', 'passport', 'issued_by', 'issued_date', 'registration'] as const
const uploadedFiles = ref<Attachment[]>([])
const selectedContact = ref('')
const selectedRequisite = ref('')
const customerRevision = ref('')
const customerLoading = ref(false)
const customerStatus = ref('')
const customerError = ref('')
const requisites = ref<CustomerDetails['requisites']>([])
let customerSequence = 0
const identityFields = ['passport', 'issued_by', 'issued_date', 'registration'] as const
const personFields = ['customer', 'phone', 'email', ...identityFields] as const
const chosenTemplate = computed(() => card.value?.templates?.find(item => item.id === template.value))
const orderedTemplates = computed(() => paymentTemplates(card.value, form.scheme))
const suggested = computed(() => {
  const matches = orderedTemplates.value.filter(item => item.recommended)
  return matches.length === 1 ? matches[0] : undefined
})
const materialLabel = computed(() => card.value?.material || t(
  card.value?.material_status === 'multiple' ? 'contracts.materialMultiple'
    : card.value?.material_status === 'unresolved' || card.value?.lookup_warnings?.includes('material') ? 'contracts.unavailable' : 'contracts.empty'
))
const recommendation = computed(() => {
  if (!form.scheme) return t('contracts.choosePaymentFirst')
  if (!orderedTemplates.value.length) return t('contracts.noScheduleTemplate', { schedule: termsLabel.value || form.scheme })
  if (suggested.value) return t('contracts.paymentRecommendation', { template: suggested.value.label })
  return t(orderedTemplates.value.some(item => item.recommended)
    ? 'contracts.recommendation' : 'contracts.noRecommendation', { material: materialLabel.value })
})
const isCompany = computed(() => chosenTemplate.value?.customer_type === 'company')
const contactChoices = computed(() => [
  ...(card.value?.contacts ?? []).map(item => ({ label: [item.name, item.phone].filter(Boolean).join(' · ') || t('contracts.customerData.contactFallback', { id: item.id }), value: String(item.id) })),
  { label: t('contracts.customerData.manual'), value: 'manual' }
])
const requisiteChoices = computed(() => [
  ...requisites.value.map(item => ({ label: item.name || t('contracts.customerData.requisiteFallback', { id: item.id }), value: String(item.id) })),
  { label: t('contracts.customerData.manualPassport'), value: '0' }
])
const isPickup = computed(() => chosenTemplate.value?.kind === 'pickup')
const fields = computed(() => allFields.filter(key => (!isCompany.value || key !== 'customer')
  && (chosenTemplate.value || !(personFields as readonly string[]).includes(key))
  && (!isCompany.value || !(identityFields as readonly string[]).includes(key))))
const documentScheme = computed(() => chosenTemplate.value?.document_payment_schedule || form.scheme)
const totals = computed(() => paymentAmounts(form.amount, documentScheme.value))
const paymentStages = computed(() => totals.value.map((amount, index) => {
  const label = documentScheme.value === '50/20/30'
    ? t('contracts.installment', { index: index + 1 })
    : t(index === 2 ? balanceLabelKey(chosenTemplate.value, form.variant) : `contracts.stage${index}`)
  return { amount, label }
}).filter(stage => Number(stage.amount) > 0))
const issues = computed(() => contractIssues(form, {
  template: template.value, templateConfirmed: templateConfirmed.value,
  product: product.value, schemeId: selectedScheme.value,
  attachmentsConfirmed: confirmed.value, attachments: attachments.value,
  passportPending: !chosenTemplate.value || isCompany.value, templateMeta: chosenTemplate.value,
  customerChosen: !chosenTemplate.value || Boolean(selectedContact.value),
  requisiteChosen: requisites.value.length < 2 || Boolean(selectedRequisite.value)
}))
const canGenerate = computed(() => loaded.value && issues.value.length === 0 && !busy.value && !customerLoading.value)
const librarySchemes = computed(() => {
  const material = card.value?.templates?.find(item => item.id === template.value)?.material || card.value?.material_code
  return (card.value?.schemes ?? []).filter(item => item.material === material || !item.material)
})
// Fetch library previews only when the manager opens the windowsill options.
watch([product, librarySchemes], async ([kind, schemes], _, onCleanup) => {
  if (props.mode !== 'portal' || kind !== 'window') return
  let active = true
  onCleanup(() => { active = false })
  for (const item of schemes) {
    if (!active) return
    if (item.preview) continue
    try {
      const blob = await request<Blob>(`assets/${encodeURIComponent(item.id)}`)
      if (active) item.preview = URL.createObjectURL(blob)
    } catch { if (active) item.previewUnavailable = true }
  }
})
const schemeItems = computed(() => [
  ...(card.value?.attachments ?? []),
  ...librarySchemes.value
].map(item => ({ label: item.name, value: item.id })))
const choices = computed(() => ({
  variants: (chosenTemplate.value?.available_variants ?? ['1', '2']).map(value => ({ label: t(`contracts.variant${value}`), value })),
  products: [{ label: t('contracts.window'), value: 'window' }, { label: t('contracts.other'), value: 'other' }],
  templates: orderedTemplates.value.map(item => ({ label: item.label + (item.recommended ? ` · ${t('contracts.recommended')}` : ''), value: item.id })),
  payments: (card.value?.payment_options?.terms ?? []).map(item => ({ label: item.label, value: item.label })),
  methods: (card.value?.payment_options?.methods ?? []).map(item => ({ label: item.label, value: item.label })),
  recipients: [{ value: 'self', label: t('contracts.pickupSelf') }, { value: 'delegate', label: t('contracts.pickupDelegate') }]
}))
function selectTerms(label: string) {
  termsLabel.value = label
  form.scheme = card.value?.payment_options?.terms.find(item => item.label === label)?.code ?? ''
  templateConfirmed.value = false
  template.value = suggested.value?.id || ''
}
function selectMethod(label: string) {
  methodLabel.value = label
  form.method = card.value?.payment_options?.methods.find(item => item.label === label)?.code ?? ''
}
watch(form, () => { confirmed.value = false; clearDownload() })
watch([template, () => form.variant], () => {
  templateConfirmed.value = false
  clearDownload()
})
watch(template, value => {
  selectedScheme.value = ''
  const chosen = card.value?.templates?.find(item => item.id === value)
  if (chosen) {
    form.max_days = chosen.max_days
    if (!chosen.available_variants.includes(form.variant)) form.variant = chosen.available_variants[0]!
  }
})
watch([product, selectedScheme], () => {
  const chosen = product.value === 'window'
    ? [...(card.value?.attachments ?? []), ...(card.value?.schemes ?? [])].find(item => item.id === selectedScheme.value)
    : undefined
  attachments.value = reconcileAttachments(attachments.value, card.value?.attachments ?? [], uploadedFiles.value, chosen)
  confirmed.value = false
  clearDownload()
})
function clearIdentity() {
  for (const key of identityFields) form[key] = ''
}
function resetCustomer() {
  for (const key of personFields) form[key] = ''
  customerRevision.value = ''
  selectedRequisite.value = ''
  customerStatus.value = ''
  customerError.value = ''
  confirmed.value = false
  clearDownload()
}
async function loadCustomer(requisiteId = 0, manualRequisite = false) {
  const contactId = cardIdentifier(selectedContact.value)
  if (!contactId || !card.value || customerLoading.value) return
  const sequence = ++customerSequence
  resetCustomer()
  customerLoading.value = true
  try {
    const details = await request<CustomerDetails>('customer', {
      revision: card.value.revision, contact_id: contactId, requisite_id: requisiteId
    })
    if (sequence !== customerSequence) return
    for (const key of personFields) form[key] = details[key]
    requisites.value = details.requisites
    selectedRequisite.value = details.requisite_id ? String(details.requisite_id) : manualRequisite || details.requisites.length < 2 ? '0' : ''
    customerRevision.value = details.customer_revision
    customerStatus.value = details.passport_status
  } catch {
    if (sequence === customerSequence) customerError.value = t('contracts.customerData.failed')
  } finally {
    if (sequence === customerSequence) customerLoading.value = false
  }
}
function changeRequisite(value: unknown) {
  selectedRequisite.value = String(value)
  void loadCustomer(Number(value), value === '0')
}
watch([selectedContact, () => chosenTemplate.value?.customer_type], () => {
  customerSequence++
  customerLoading.value = false
  requisites.value = []
  if (isCompany.value || !chosenTemplate.value) {
    clearIdentity()
    customerRevision.value = ''
    return
  }
  resetCustomer()
  if (selectedContact.value === 'manual') customerStatus.value = 'manual'
  else if (selectedContact.value) void loadCustomer()
})
async function request<T>(path: string, body?: Record<string, unknown>): Promise<T> {
  return props.mode === 'portal'
    ? await api.contractCall<T>(Number(lookupId.value), path, body)
    : await api.localContractCall<T>(path, body)
}
function clearDownload() {
  downloaded.value = false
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
    const item = await request<Attachment>('executive', { name: file.name, data: dataUrl.split(',')[1] })
    item.preview = URL.createObjectURL(file)
    uploadedFiles.value.push(item)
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
    const blob = await request<Blob>('generate', {
      revision: card.value?.revision,
      ...form, amount: form.amount.replace(/\s/g, ''),
      contact_id: isCompany.value ? 0 : cardIdentifier(selectedContact.value) ?? 0,
      requisite_id: isCompany.value ? 0 : Number(selectedRequisite.value) || 0,
      customer_revision: isCompany.value ? '' : customerRevision.value,
      template: template.value, template_confirmed: templateConfirmed.value,
      product: product.value, scheme_id: product.value === 'window' ? selectedScheme.value : '',
      attachment_ids: attachments.value.filter(item => item.included).map(item => item.id),
      attachments_confirmed: confirmed.value
    })
    // Clear identity data after generation; the downloaded contract is the output.
    form.passport = ''
    form.issued_by = ''
    form.issued_date = ''
    form.registration = ''
    await nextTick()
    download.value = URL.createObjectURL(blob)
  } catch (failure) {
    error.value = t(`contracts.${await contractErrorKey(failure)}`)
  } finally {
    busy.value = false
  }
}
async function openCard(id: number) {
  lookupId.value = String(id)
  await loadCard(true)
}
async function openSelection(ids: number[]) {
  if (!ids.length) return
  queue.value = ids
  await openCard(ids[0]!)
}
async function openSnapshot() {
  queue.value = []
  await loadCard()
}
async function loadCard(fromLive = false) {
  if (busy.value || retrieving.value || fromLive && !cardIdentifier(lookupId.value)) return
  retrieving.value = true
  loaded.value = false
  error.value = ''
  clearDownload()
  for (const item of [...(card.value?.attachments ?? []), ...(card.value?.schemes ?? [])]) {
    if (item.preview) URL.revokeObjectURL(item.preview)
  }
  for (const item of uploadedFiles.value) if (item.preview) URL.revokeObjectURL(item.preview)
  clearIdentity()
  card.value = undefined
  customerSequence++
  customerLoading.value = false
  selectedContact.value = ''
  requisites.value = []
  customerRevision.value = ''
  customerError.value = ''
  customerStatus.value = ''
  uploadedFiles.value = []
  attachments.value = []
  template.value = ''
  form.variant = '1'
  product.value = ''
  selectedScheme.value = ''
  confirmed.value = false
  templateConfirmed.value = false
  try {
    if (fromLive && props.mode === 'local') await request('load', { id: cardIdentifier(lookupId.value) })
    card.value = await request<ContractCard>('card')
    if (fromLive && card.value.source_id !== Number(lookupId.value)) throw new Error('Card changed')
    if (queue.value.length && !card.value.eligible) {
      error.value = t('contracts.wrongStage', { stage: card.value.stage })
      pickerVisible.value = true
      return
    }
    lookupId.value = String(card.value.source_id)
    selectedContact.value = card.value.default_contact_id ? String(card.value.default_contact_id)
      : card.value.contacts?.length ? '' : 'manual'
    for (const key of ['number', 'date', 'customer', 'phone', 'email', 'amount', 'scheme', 'method'] as const) {
      Object.assign(form, { [key]: card.value[key] })
    }
    const days = (value: unknown) => Number.isInteger(Number(value)) && Number(value) > 0 ? Number(value) : undefined
    form.min_days = days(card.value.min_days)
    form.max_days = days(card.value.max_days)
    form.passport = ''
    form.issued_by = ''
    form.issued_date = ''
    form.registration = ''
    for (const field of companyFields) form[field] = ''
    form.pickup_recipient = ''
    form.pickup_delegate = ''
    termsLabel.value = card.value.payment_terms || ''
    methodLabel.value = card.value.payment_method_label || ''
    template.value = suggested.value?.id || ''
    const all = props.mode === 'portal' ? card.value.attachments : [...card.value.attachments, ...card.value.schemes]
    for (const item of all) {
      try {
        item.preview = URL.createObjectURL(await request<Blob>(`assets/${encodeURIComponent(item.id)}`))
      } catch {
        item.previewUnavailable = true
      }
    }
    attachments.value = card.value.attachments.filter(item => item.role !== 'scheme').map(item => ({ ...item, included: true }))
    loaded.value = true
    pickerVisible.value = false
  } catch (failure) {
    pickerVisible.value = true
    const message = (failure as { data?: { error?: unknown } }).data?.error
    error.value = typeof message === 'string' ? message : t('contracts.loadFailed')
  } finally {
    retrieving.value = false
  }
}
onMounted(async () => {
  try {
    if (props.mode === 'local') {
      if (!import.meta.dev || String(config.public.contractPrototype) !== '1') throw new Error('Local prototype is disabled')
      await setLocale('ru')
    }
  } catch (failure) {
    processErrorGlobal(failure)
  } finally {
    initializing.value = false
  }
})
onUnmounted(() => {
  customerSequence++
  clearIdentity()
  clearDownload()
  for (const item of [...(card.value?.attachments ?? []), ...(card.value?.schemes ?? []), ...uploadedFiles.value]) {
    if (item.preview) URL.revokeObjectURL(item.preview)
  }
})
</script>

<template>
  <B24DashboardPanel id="local-contracts" :b24ui="{ body: 'p-5 overflow-y-auto' }">
    <template #header>
      <B24DashboardNavbar v-if="!embedded" :title="t('contracts.title')" />
    </template>
    <template #body>
      <B24Alert v-if="busy" :title="t('contracts.working')" class="mx-auto mb-4 max-w-5xl" />
      <div class="mx-auto w-full min-w-0 max-w-5xl space-y-5 pb-12" :inert="busy" :aria-busy="busy">
        <B24Button v-if="loaded && !pickerVisible" :label="t('contracts.picker.back')" color="air-secondary" @click="pickerVisible = true" />
        <B24Button v-if="mode === 'portal' && pickerVisible" to="/" :label="t('contracts.picker.home')" color="air-secondary" />
        <B24Alert color="air-primary" :title="t(mode === 'portal' ? 'contracts.readOnlyTitle' : 'contracts.localTitle')" :description="t(mode === 'portal' ? 'contracts.readOnlyDescription' : 'contracts.localDescription')" />
        <ContractPicker v-if="!initializing && pickerVisible" :mode="mode" :embedded="embedded" :disabled="busy || retrieving" @open="openSelection" @snapshot="openSnapshot" />
        <B24Button v-if="loaded && pickerVisible" :label="t('contracts.picker.returnTo', { id: card?.source_id })" color="air-secondary" @click="pickerVisible = false" />
        <B24Alert v-if="loaded && !pickerVisible && card?.stage && !card.eligible" :title="t('contracts.snapshotStage', { stage: card.stage })" color="air-secondary" />
        <B24Alert v-if="error" color="air-primary-alert" :title="error" />
        <B24Alert v-if="retrieving" :title="t('contracts.picker.loading')" />
        <B24Skeleton v-if="initializing || retrieving" class="h-72" />
        <template v-if="loaded && !pickerVisible">
          <p v-if="queue.length > 1 && queueIndex >= 0">{{ t('contracts.picker.progress', { index: queueIndex + 1, total: queue.length }) }}</p>
          <B24Alert v-if="card?.field_warnings?.length" :title="t('contracts.fieldWarnings')" color="air-secondary" />
          <B24Alert v-if="card?.lookup_warnings?.length" :title="t('contracts.lookupWarnings')" color="air-secondary" />
          <B24Card>
            <template #header><h2 class="text-lg font-semibold">{{ t('contracts.payment') }}</h2></template>
            <B24Alert v-if="isCompany" :title="t('contracts.companyPayment')" color="air-secondary" class="mb-4" />
            <div class="grid gap-4 md:grid-cols-2">
              <B24FormField :label="t('contracts.termsField')" required>
                <p v-if="card?.scheme">{{ termsLabel }}</p>
                <template v-else>
                  <p v-if="card?.payment_terms">{{ card.payment_terms }}</p>
                  <B24Select :model-value="termsLabel" :items="choices.payments" :placeholder="t('contracts.choose')" class="w-full" @update:model-value="selectTerms" />
                </template>
              </B24FormField>
              <B24FormField :label="t('contracts.methodField')" required>
                <p v-if="card?.method">{{ methodLabel || t('contracts.' + card.method) }}</p>
                <template v-else>
                  <p v-if="card?.payment_method_label">{{ card.payment_method_label }}</p>
                  <B24Select :model-value="methodLabel" :items="choices.methods" :placeholder="t('contracts.choose')" class="w-full" @update:model-value="selectMethod" />
                </template>
              </B24FormField>
            </div>
            <p v-if="card?.prepayment_amount" class="mt-2">{{ t('contracts.advanceOnCard', { amount: card.prepayment_amount }) }}</p>
            <div class="mt-4 grid grid-cols-2 gap-3 md:grid-cols-4">
              <div v-for="stage in paymentStages" :key="stage.label" class="rounded-lg bg-gray-50 p-3">
                <p class="text-sm">{{ stage.label }}</p><p class="font-semibold">{{ stage.amount }} ₽</p>
              </div>
            </div>
          </B24Card>
          <B24Card>
            <template #header><h2 class="text-lg font-semibold">{{ t('contracts.source', { id: card?.source_id }) }}</h2></template>
            <p v-if="readAt" class="mb-2 text-sm">{{ t('contracts.picker.readAt', { time: readAt }) }}</p>
            <p class="mb-4 text-sm">{{ t('contracts.sourceNote') }}</p>
            <B24Alert :title="t('contracts.materialFromCard')" :description="materialLabel" color="air-primary" class="mb-4" />
            <p v-if="card?.delivery_type" class="mb-4">{{ t('contracts.deliveryFromCard', { delivery: card.delivery_type }) }}</p>
            <div class="grid gap-4 md:grid-cols-2">
              <B24FormField :label="t('contracts.variant')" :help="chosenTemplate?.available_variants.length === 1 ? t('contracts.oneVariant') : undefined"><B24Select v-model="form.variant" :items="choices.variants" class="w-full" /></B24FormField>
              <B24FormField :label="t('contracts.product')" required><B24Select v-model="product" :items="choices.products" :placeholder="t('contracts.choose')" class="w-full" /></B24FormField>
              <B24FormField :label="t('contracts.template')" :help="recommendation" required>
                <B24Select v-model="template" :disabled="!orderedTemplates.length" :items="choices.templates" :placeholder="t('contracts.choose')" :b24ui="{ root: 'w-full', viewport: 'w-[min(28rem,90vw)]', item: 'h-auto min-h-9 py-2', itemLabel: 'whitespace-normal' }" class="w-full" />
              </B24FormField>
              <B24Alert v-if="chosenTemplate?.document_payment_schedule && chosenTemplate.document_payment_schedule !== form.scheme" :title="t('contracts.templateTermsNotice', { schedule: documentScheme })" :description="t('contracts.templateTermsHelp', { filter: form.scheme })" color="air-secondary" class="md:col-span-2" />
              <B24Checkbox v-model="templateConfirmed" :disabled="!template" variant="list" :label="t('contracts.templateApproved')" class="self-center" />
            </div>
          </B24Card>
          <B24Card>
            <template #header><h2 class="text-lg font-semibold">{{ t('contracts.data') }}</h2></template>
            <B24Alert v-if="!chosenTemplate" :title="t('contracts.customerData.chooseTemplate')" color="air-secondary" class="mb-4" />
            <template v-if="chosenTemplate && !isCompany">
              <B24Alert v-if="card?.contacts_incomplete" :title="t('contracts.customerData.contactsIncomplete')" color="air-secondary" class="mb-4" />
              <B24FormField :label="t('contracts.customerData.title')" :help="t('contracts.customerData.help')" required class="mb-4">
                <B24Select v-model="selectedContact" :items="contactChoices" :placeholder="t('contracts.choose')" :disabled="customerLoading" class="w-full" />
              </B24FormField>
              <B24FormField v-if="requisites.length > 1" :label="t('contracts.customerData.requisite')" required class="mb-4">
                <B24Select :model-value="selectedRequisite" :items="requisiteChoices" :placeholder="t('contracts.choose')" :disabled="customerLoading" class="w-full" @update:model-value="changeRequisite" />
              </B24FormField>
              <B24Alert v-if="customerLoading" :title="t('contracts.customerData.loading')" class="mb-4" />
              <B24Alert v-else-if="customerError" :title="customerError" color="air-primary-alert" class="mb-4" />
              <B24Alert v-else-if="customerStatus" :title="t(`contracts.customerData.status.${customerStatus}`)" color="air-secondary" class="mb-4" />
              <p class="mb-4 text-sm">{{ t('contracts.customerData.privacy') }}</p>
              <B24Button v-if="cardIdentifier(selectedContact) && chosenTemplate" :label="t('contracts.customerData.reload')" color="air-secondary" :disabled="customerLoading" class="mb-4" @click="loadCustomer(Number(selectedRequisite) || 0, selectedRequisite === '0')" />
            </template>
            <div class="grid gap-4 md:grid-cols-2">
              <B24FormField v-for="key in fields" :key="key" :label="t(`contracts.fields.${key}`)" :required="key !== 'email'">
                <B24Input v-model="form[key]" :disabled="customerLoading && (personFields as readonly string[]).includes(key)" :type="key === 'date' || key === 'issued_date' ? 'date' : 'text'" :autocomplete="key.startsWith('issued') || key === 'passport' || key === 'registration' ? 'off' : undefined" class="w-full" />
              </B24FormField>
              <B24FormField :label="t('contracts.minDays')"><B24InputNumber v-model="form.min_days" :min="1" :max="365" /></B24FormField>
              <B24FormField :label="t('contracts.maxDays')" :help="t('contracts.maxDaysHelp')"><B24InputNumber v-model="form.max_days" :min="form.min_days" :max="365" /></B24FormField>
            </div>
          </B24Card>
          <B24Card v-if="isCompany">
            <template #header><h2 class="text-lg font-semibold">{{ t('contracts.companyTitle') }}</h2></template>
            <p class="mb-4 text-sm">{{ t('contracts.companyHelp') }}</p>
            <div class="grid gap-4 md:grid-cols-2">
              <B24FormField v-for="field in companyFields" :key="field" :label="t(`contracts.companyFields.${field}`)" required>
                <B24Input v-model="form[field]" class="w-full" />
              </B24FormField>
            </div>
          </B24Card>
          <B24Card v-if="chosenTemplate?.pickup_power_of_attorney">
            <template #header><h2 class="text-lg font-semibold">{{ t('contracts.pickupTitle') }}</h2></template>
            <B24FormField :label="t('contracts.pickupRecipient')" required><B24Select v-model="form.pickup_recipient" :items="choices.recipients" :placeholder="t('contracts.choose')" class="w-full" /></B24FormField>
            <B24FormField v-if="form.pickup_recipient === 'delegate'" :label="t('contracts.pickupDelegateName')" :help="t('contracts.pickupAuthorityHelp')" required class="mt-4"><B24Input v-model="form.pickup_delegate" class="w-full" /></B24FormField>
          </B24Card>

          <B24Card v-if="product === 'window'">
            <template #header><h2 class="text-lg font-semibold">{{ t('contracts.baseScheme') }}</h2></template>
            <B24FormField :label="t('contracts.baseScheme')" :help="t('contracts.schemeHelp')" required>
              <B24Select v-model="selectedScheme" :items="schemeItems" :placeholder="t('contracts.choose')" class="w-full" />
            </B24FormField>
            <div class="mt-4 grid grid-cols-2 gap-3 md:grid-cols-3">
              <B24Card v-for="item in librarySchemes" :key="item.id">
                <img v-if="item.preview" :src="item.preview" :alt="item.name" class="h-28 w-full object-contain">
                <p class="my-2 text-xs">{{ item.name }}</p>
                <B24Button :label="t('contracts.selectScheme')" color="air-secondary" @click="selectedScheme = item.id" />
              </B24Card>
            </div>
          </B24Card>
          <B24Card>
            <template #header><h2 class="text-lg font-semibold">{{ t('contracts.attachments') }}</h2></template>
            <p class="mb-4 text-sm">{{ t('contracts.attachmentHelp') }}</p>
            <B24Alert v-if="!attachments.some(item => item.included && item.role === 'executive')" :title="t('contracts.executiveMissing')" color="air-secondary" class="mb-4" />
            <B24FormField v-if="mode === 'local'" :label="t('contracts.uploadExecutive')" :help="t('contracts.uploadHelp')" class="mb-4">
              <B24Input type="file" accept="image/jpeg,image/png" :disabled="busy" @change="uploadExecutive" />
            </B24FormField>
            <div class="grid gap-3 md:grid-cols-2">
              <div v-for="(item, index) in attachments" :key="item.id" class="rounded-lg border border-gray-200 p-3">
                <img v-if="item.preview" :src="item.preview" :alt="item.name" class="h-40 w-full object-contain">
                <p v-if="item.previewUnavailable" class="text-sm text-red-700">{{ t('contracts.previewUnavailable') }}</p>
                <p class="my-2 break-all text-sm">{{ index + 1 }}. {{ item.name }}</p>
                <div class="flex flex-wrap items-center gap-2">
                  <B24Checkbox v-model="item.included" variant="list" :label="t('contracts.include')" :disabled="item.role === 'scheme'" @update:model-value="changeIncluded" />
                  <B24Button :label="t('contracts.up')" :disabled="index === 0" color="air-secondary" size="xs" @click="move(index, -1)" />
                  <B24Button :label="t('contracts.down')" :disabled="index === attachments.length - 1" color="air-secondary" size="xs" @click="move(index, 1)" />
                </div>
              </div>
            </div>
            <B24Checkbox v-model="confirmed" variant="list" :label="t('contracts.orderApproved')" class="mt-5" />
          </B24Card>
          <B24Alert :title="t(isPickup ? 'contracts.retainedPickup' : 'contracts.retained')" :description="t('contracts.reviewNote')" color="air-secondary" />
          <B24Card v-if="issues.length">
            <p class="mb-2 font-semibold">{{ t('contracts.checkBeforeGenerate') }}</p>
            <ul class="list-disc space-y-1 pl-5 text-sm">
              <li v-for="issue in issues" :key="issue">{{ t(`contracts.validation.${issue}`) }}</li>
            </ul>
          </B24Card>
          <div class="flex flex-wrap items-center gap-4">
            <B24Button :label="t('contracts.generate')" :disabled="!canGenerate" :loading="busy" @click="generate" />
            <B24Button v-if="download" :to="download" :download="`Договор-${card?.source_id}.zip`" :label="t('contracts.download')" color="air-primary-success" @click="downloaded = true" />
            <p v-else class="text-sm">{{ t('contracts.requiredNote') }}</p>
            <B24Button v-if="nextCard && downloaded" :label="t('contracts.picker.next', { id: nextCard })" color="air-secondary" @click="openCard(nextCard)" />
          </div>
        </template>
      </div>
    </template>
  </B24DashboardPanel>
</template>
