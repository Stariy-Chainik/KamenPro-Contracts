export type Attachment = { id: string, name: string, role?: string, material?: string, preview?: string, previewUnavailable?: boolean }
export type ContractListItem = { id: number, title: string, number: string, amount: string, material: string }
export type ContractList = { portal?: string, employee?: number, items: ContractListItem[], next_before: number | null, stage: string }
export type ContractContact = { id: number, name: string, phone: string }
export type CustomerDetails = {
  contact_id: number, requisite_id: number, customer_revision: string,
  customer: string, phone: string, email: string,
  passport: string, issued_by: string, issued_date: string, registration: string,
  requisites: { id: number, name: string }[], passport_status: string
}
export function cardIdentifier(value: string): number | null {
  const text = value.trim()
  const identifier = Number(text)
  return /^[1-9]\d*$/.test(text) && Number.isSafeInteger(identifier) && identifier <= 2147483647 ? identifier : null
}
export type ContractTemplate = {
  id: string, label: string, material: string, recommended: boolean, min_days: number, max_days: number,
  kind: 'preliminary' | 'turnkey' | 'pickup', customer_type: 'individual' | 'company',
  available_variants: string[], payment_schedules: string[], payment_methods: string[],
  document_payment_schedule?: string
  pickup_power_of_attorney?: boolean, balance_moments?: Record<string, 'acceptance' | 'before_shipment'>
}
export const companyFields = ['company_name', 'company_ogrn', 'company_inn', 'company_kpp', 'company_address', 'company_director', 'company_director_genitive', 'company_bank', 'company_account', 'company_bik', 'company_corr_account'] as const
export type CompanyField = typeof companyFields[number]
export type PaymentOption = { label: string, code: string }
export type ContractCard = {
  payment_options?: { terms: PaymentOption[], methods: PaymentOption[] }
  payment_method_label?: string
  contacts?: ContractContact[]
  contacts_incomplete?: boolean
  default_contact_id?: number | null
  read_at?: string
  revision?: string
  eligible?: boolean
  stage?: string
  field_warnings?: string[]
  lookup_warnings?: string[]
  passport_pending?: boolean
  delivery_type?: string
  suggested_template?: string
  material_code?: string
  material_status?: 'resolved' | 'empty' | 'unresolved' | 'multiple'
  templates?: ContractTemplate[]
  source_id: number
  number: string
  date: string
  customer: string
  phone: string
  email: string
  address: string
  amount: string
  material: string
  min_days: number
  max_days: number
  scheme: string
  method: string
  payment_terms: string
  prepayment_amount: string | null
  attachments: Attachment[]
  schemes: Attachment[]
}

export type SelectedAttachment = Attachment & { included: boolean }

export function amountInKopecks(amount: string): number | null {
  const match = /^(\d+)(?:[.,](\d+))?$/.exec(amount.replace(/\s/g, ''))
  if (!match || match[1]!.length > 10) return null
  const fraction = (match[2] ?? '').padEnd(3, '0')
  const whole = BigInt(match[1]!)
  if (whole === 999999999n && fraction.slice(0, 2) === '99' && /[1-9]/.test(fraction.slice(2))) return null
  const cents = whole * 100n + BigInt(fraction.slice(0, 2)) + (fraction[2]! >= '5' ? 1n : 0n)
  return cents > 0n && cents <= 99999999999n ? Number(cents) : null
}

export function paymentAmounts(amount: string, scheme: string): string[] {
  const schedules: Record<string, number[]> = {
    '70/30': [70, 0, 30], '80/20': [80, 0, 20], '50/20/20/10': [50, 20, 20, 10], '50/20/30': [50, 20, 30], '100': [100, 0, 0]
  }
  const percentages = schedules[scheme]
  const total = amountInKopecks(amount)
  if (!percentages || total === null) return []
  let remaining = total
  const amounts = percentages.slice(0, -1).map(percent => {
    const cents = Math.min(Math.floor((total * percent + 50) / 100), remaining)
    remaining -= cents
    return cents
  })
  return [...amounts, remaining].map(cents => (cents / 100).toFixed(2))
}

export function paymentTemplates(card: ContractCard | undefined, scheme: string): ContractTemplate[] {
  if (!scheme || !card) return []
  const special = scheme === '100' || scheme === '50/20/20/10'
  const pickup = card.delivery_type?.trim().toLowerCase() === 'самовывоз'
  return (card.templates ?? []).filter(item => item.payment_schedules.includes(scheme))
    .map(item => ({ ...item, recommended: item.material === card.material_code && (special || !pickup || item.kind === 'pickup') }))
    .sort((a, b) => Number(b.recommended) - Number(a.recommended))
}

export function balanceLabelKey(template: ContractTemplate | undefined, variant: string): string {
  if (template?.kind !== 'pickup') return 'contracts.stage2'
  return template.balance_moments?.[variant] === 'before_shipment'
    ? 'contracts.pickupBalanceBeforeShipment'
    : 'contracts.pickupBalance'
}

export function reconcileAttachments(current: SelectedAttachment[], source: Attachment[], uploads: Attachment[], chosen?: Attachment): SelectedAttachment[] {
  const available = new Map([...source.filter(item => item.role !== 'scheme'), ...uploads].map(item => [item.id, item]))
  if (chosen) available.set(chosen.id, { ...chosen, role: 'scheme' })
  const result: SelectedAttachment[] = []
  for (const previous of current) {
    const item = available.get(previous.id)
    if (!item) continue
    result.push({ ...item, included: item.role === 'scheme' || previous.role !== 'scheme' && previous.included })
    available.delete(item.id)
  }
  for (const item of available.values()) result.push({ ...item, included: true })
  return result
}

export type ContractForm = Partial<Record<CompanyField, string>> & {
  variant: string, number: string, date: string, customer: string, phone: string, email: string,
  address: string, amount: string, scheme: string, method: string,
  min_days: number | undefined, max_days: number | undefined,
  passport: string, issued_by: string, issued_date: string, registration: string,
  pickup_recipient?: string, pickup_delegate?: string
}

export function contractIssues(form: ContractForm, selection: {
  template: string, templateConfirmed: boolean, product: string, schemeId: string,
  attachmentsConfirmed: boolean, attachments: SelectedAttachment[], passportPending: boolean,
  templateMeta?: ContractTemplate
  customerChosen?: boolean, requisiteChosen?: boolean
}): string[] {
  const issues: string[] = []
  const meta = selection.templateMeta
  for (const field of ['number', 'customer', 'phone', 'address'] as const) {
    if (field === 'customer' && meta?.customer_type === 'company') continue
    if (!form[field].trim()) issues.push(field)
  }
  if (meta?.customer_type === 'company') {
    for (const field of companyFields) if (!form[field]?.trim()) issues.push(field)
    for (const [field, length] of Object.entries({ company_ogrn: 13, company_inn: 10, company_kpp: 9, company_bik: 9, company_account: 20, company_corr_account: 20 })) {
      if (form[field as CompanyField]?.trim() && !new RegExp(`^\\d{${length}}$`).test(form[field as CompanyField]!)) issues.push(field)
    }
  }
  if (meta?.pickup_power_of_attorney) {
    if (!['self', 'delegate'].includes(form.pickup_recipient ?? '')) issues.push('pickupRecipient')
    if (form.pickup_recipient === 'delegate' && !form.pickup_delegate?.trim()) issues.push('pickupDelegate')
  }
  const validDate = (value: string) => /^\d{4}-\d{2}-\d{2}$/.test(value)
    && !value.startsWith('0000-')
    && Number.isFinite(Date.parse(value + 'T00:00:00Z'))
    && new Date(value + 'T00:00:00Z').toISOString().slice(0, 10) === value
  if (!validDate(form.date)) issues.push('date')
  if (amountInKopecks(form.amount) === null) issues.push('amount')
  if (!(meta?.payment_schedules ?? ['70/30', '80/20', '50/20/20/10', '100']).includes(form.scheme)) issues.push('payment')
  if (!(meta?.payment_methods ?? ['online', 'cash', 'bank']).includes(form.method)) issues.push('method')
  if (meta && !meta.available_variants.includes(form.variant)) issues.push('variant')
  if (!Number.isInteger(form.min_days) || !Number.isInteger(form.max_days)
    || form.min_days! < 1 || form.max_days! < form.min_days! || form.max_days! > 365) issues.push('days')
  if (!selection.template) issues.push('template')
  else if (!selection.templateConfirmed) issues.push('templateApproval')
  if (!['window', 'other'].includes(selection.product)) issues.push('product')
  if (selection.product === 'window' && !selection.schemeId) issues.push('baseScheme')
  const included = selection.attachments.filter(item => item.included)
  if (!included.length) issues.push('attachments')
  if (included.some(item => item.previewUnavailable)) issues.push('preview')
  if (!selection.attachmentsConfirmed) issues.push('orderApproval')
  if (meta?.customer_type !== 'company' && selection.customerChosen === false) issues.push('customerChoice')
  if (meta?.customer_type !== 'company' && selection.requisiteChosen === false) issues.push('requisiteChoice')
  if (meta?.customer_type !== 'company' && !selection.passportPending && (!form.passport.trim() || !form.issued_by.trim()
    || !validDate(form.issued_date) || !form.registration.trim())) issues.push('passport')
  return issues
}

export async function contractErrorKey(error: unknown): Promise<string> {
  if (!error || typeof error !== 'object') return 'failed'
  let data: unknown = 'data' in error ? error.data : undefined
  try {
    if (data instanceof Blob) data = JSON.parse(await data.text())
  } catch { return 'failed' }
  if (!data || typeof data !== 'object' || !('code' in data)) return 'failed'
  return ({ assembly_busy: 'assemblyBusy', card_changed: 'cardChanged', customer_changed: 'customerChanged', wrong_stage: 'stageChanged' } as Record<string, string>)[String(data.code)] ?? 'failed'
}
