export type ReminderMode = 'test' | 'live'
export type ReminderStatus = 'sent' | 'test' | 'skipped' | 'error' | 'closed'

export interface ReminderSettings {
  days_without_contact: number
  template: string
  company_name: string
  todo_title: string
  mode: ReminderMode
  daily_limit: number
  whatsapp_daily_limit: number
  run_time: string
  send_from: string
  send_to: string
  send_weekends: boolean
  reply_handling: 'manager' | 'admin'
  revision: number
  last_run_date: string | null
  placeholders: string[]
  timezone: string
  allowed_lines: number[]
  lines: { id: number, name: string }[]
  busy_smart_processes: number[]
  process_stages: string[]
  smart_processes: { id: number, title: string }[]
  work_stages: string[]
  auto_new: boolean
  close_on_refusal: boolean
  pipelines: { id: number, name: string, stages: { id: string, name: string, sort: number }[] }[]
}

export interface ProcessPipeline {
  id: number
  title: string
  categories: { id: number, name: string, stages: { id: string, name: string }[] }[]
}

export type ColdDecision = 'new' | 'queued' | 'later' | 'excluded' | 'sent' | 'undelivered'
export type ColdChannel = '' | 'telegram' | 'max' | 'whatsapp' | 'wazzup'

/** Channel names as the portal knows them; the filter and the badges are built from this list. */
export const channelTitles: Record<string, string> = { telegram: 'Telegram', max: 'MAX', whatsapp: 'WhatsApp', wazzup: 'Wazzup' }

export interface ColdClientItem {
  id: number
  contact_id: number
  contact_name: string
  deal_id: number
  deal_title: string
  deal_amount: number
  deal_currency: string
  deal_created_at: string | null
  source_name: string
  manager_name: string
  last_communication_at: string
  channel: ColdChannel
  decision: ColdDecision
  note: string
  result: string
  sent_at: string | null
  send_after: string | null
  replied_at: string | null
  reply_text: string
  handed_over_at: string | null
}

export interface ColdFilters {
  decision: ColdDecision
  reply: string
  bucket: string
  channel: string
  manager: string
  source: string
  amount_min: string
  amount_max: string
  created_from: string
  created_to: string
  sort: ColdSort | ''
  order: 'asc' | 'desc' | ''
}

export type ColdSort = 'amount' | 'last_contact'

export interface ColdClientsResponse {
  items: ColdClientItem[]
  total: number
  page: number
  page_size: number
  buckets: { key: string, from: number, to: number | null, count: number }[]
  summary: {
    undecided: number
    reachable: number
    no_channel: number
    queued: number
    queue_days: number
    excluded: number
    undelivered: number
    sent: number
    replied: number
    awaiting_hand_over: number
    pending: number
    pending_until: string | null
  }
  managers: { id: number, name: string }[]
  sources: { id: string, name: string }[]
  last_scan_at: string | null
  stages_selected: boolean
}

export interface ColdDecisionResult {
  updated: number
  skipped_no_channel: number
  run?: ReminderRunResult
  outside_window?: boolean
}

export type ColdTarget = { ids: number[] } | { filters: ColdFilters } | { pending: true }

export interface ColdPreview {
  count: number
  no_channel: number
  channels: string[]
  managers: string[]
  mode: ReminderMode
  delay_seconds: number
  outside_window: boolean
  send_from: string
  send_to: string
  daily_limit: number
  daily_left: number
  finish_date: string | null
  sample: { contact_name: string, manager_name: string, text: string } | null
}

export interface ReminderLogItem {
  id: number
  created_at: string
  contact_id: number
  contact_name: string
  manager_name: string
  last_communication_at: string | null
  channel: ColdChannel
  text: string
  status: ReminderStatus
  reason: string
  result: string
}

export interface ReminderRunResult {
  status: 'queued' | 'done'
  delay?: number
  run_id?: string
  candidates?: number
  sent?: number
  test?: number
  skipped?: number
  errors?: number
  error?: string
}

export type BotStatus = 'test' | 'weekend' | 'before_window' | 'after_window' | 'idle' | 'limit' | 'sending'

export interface BotState {
  status: BotStatus
  mode: ReminderMode
  send_from: string
  send_to: string
  send_weekends: boolean
  run_time: string
  daily_limit: number
  sent_today: number
  daily_left: number
  queued: number
  finish_date: string | null
  last_run_date: string | null
  last_scan_at: string | null
}

export interface TodayResponse {
  counts: {
    undecided: number
    sent_today: number
    test_today: number
    replied_today: number
    awaiting_hand_over: number
    errors_today: number
    undelivered: number
  }
  replies: ColdClientItem[]
  errors: ReminderLogItem[]
  state: BotState
  stages_selected: boolean
}

/** Short local date, e.g. "5 нояб." or "5 нояб. 2025" when it is another year. */
export function formatReminderDay(value: string | null): string {
  if (!value) {
    return '—'
  }

  const date = new Date(value)
  const sameYear = date.getFullYear() === new Date().getFullYear()
  return date.toLocaleDateString('ru-RU', { day: 'numeric', month: 'short', ...(sameYear ? {} : { year: 'numeric' }) })
}

/** Short local date-time for tables, e.g. "5 нояб., 14:20"; the year appears only when it differs. */
export function formatReminderDate(value: string | null): string {
  if (!value) {
    return '—'
  }

  return `${formatReminderDay(value)}, ${new Date(value).toLocaleTimeString('ru-RU', { hour: '2-digit', minute: '2-digit' })}`
}
