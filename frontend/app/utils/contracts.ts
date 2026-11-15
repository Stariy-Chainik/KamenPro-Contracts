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

export function paymentAmounts(amount: string, scheme: string): string[] {
  const schedules: Record<string, number[]> = {
    '70/30': [70, 0, 30], '80/20': [80, 0, 20], '50/20/30': [50, 20, 30], '100': [100, 0, 0]
  }
  const percentages = schedules[scheme]
  const value = Number(amount.replace(',', '.'))
  if (!percentages || !Number.isFinite(value) || value <= 0) return []
  const total = Math.round(value * 100)
  const first = Math.round(total * percentages[0]! / 100)
  const second = Math.round(total * percentages[1]! / 100)
  return [first, second, total - first - second].map(cents => (cents / 100).toFixed(2))
}
