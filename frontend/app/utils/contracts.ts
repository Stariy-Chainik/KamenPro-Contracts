export type Attachment = { id: string, name: string, role?: string, material?: string, preview?: string, previewUnavailable?: boolean }
export type ContractCard = {
  revision?: string
  eligible?: boolean
  stage?: string
  field_warnings?: string[]
  lookup_warnings?: string[]
  passport_pending?: boolean
  material_code?: string
  templates?: { id: string, label: string, material: string, recommended: boolean, max_days: number }[]
  source_id: number
  number: string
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
    '70/30': [70, 0, 30], '80/20': [80, 0, 20], '50/20/30': [50, 20, 30], '100': [100, 0, 0]
  }
  const percentages = schedules[scheme]
  const total = amountInKopecks(amount)
  if (!percentages || total === null) return []
  const first = Math.floor((total * percentages[0]! + 50) / 100)
  const second = Math.floor((total * percentages[1]! + 50) / 100)
  return [first, second, total - first - second].map(cents => (cents / 100).toFixed(2))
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

export type ContractForm = {
  variant: string, number: string, date: string, customer: string, phone: string, email: string,
  address: string, amount: string, scheme: string, method: string,
  min_days: number | undefined, max_days: number | undefined,
  passport: string, issued_by: string, issued_date: string, registration: string
}

export function contractIssues(form: ContractForm, selection: {
  template: string, templateConfirmed: boolean, product: string, schemeId: string,
  attachmentsConfirmed: boolean, attachments: SelectedAttachment[], passportPending: boolean
}): string[] {
  const issues: string[] = []
  for (const field of ['number', 'customer', 'phone', 'address'] as const) {
    if (!form[field].trim()) issues.push(field)
  }
  const validDate = (value: string) => /^\d{4}-\d{2}-\d{2}$/.test(value)
    && !value.startsWith('0000-')
    && Number.isFinite(Date.parse(value + 'T00:00:00Z'))
    && new Date(value + 'T00:00:00Z').toISOString().slice(0, 10) === value
  if (!validDate(form.date)) issues.push('date')
  if (amountInKopecks(form.amount) === null) issues.push('amount')
  if (!['70/30', '80/20', '50/20/30', '100'].includes(form.scheme)) issues.push('payment')
  if (!['online', 'cash', 'bank'].includes(form.method)) issues.push('method')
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
  if (!selection.passportPending && (!form.passport.trim() || !form.issued_by.trim()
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
  return ({ card_changed: 'cardChanged', wrong_stage: 'stageChanged' } as Record<string, string>)[String(data.code)] ?? 'failed'
}
