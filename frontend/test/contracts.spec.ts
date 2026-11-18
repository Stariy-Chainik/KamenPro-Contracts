import { describe, expect, it } from 'vitest'
import { desktopContractUrl, readContractHandoff } from '../app/utils/contractHandoff'
import type { Attachment, ContractCard, ContractForm, ContractTemplate, SelectedAttachment } from '../app/utils/contracts'
import { balanceLabelKey, cardIdentifier, companyFields, contractErrorKey, contractIssues, paymentAmounts, paymentTemplates, reconcileAttachments } from '../app/utils/contracts'

describe('sales record identifier', () => {
  it('accepts an internal ID and rejects contract numbers and unsafe values', () => {
    expect(cardIdentifier(' 15095 ')).toBe(15095)
    for (const value of ['', '0', '-1', '1.5', '2867-26сп', '1e4', '2147483648', '015095']) {
      expect(cardIdentifier(value)).toBeNull()
    }
  })
})

describe('contract payment preview', () => {
  it('shows all payment stages and keeps kopecks', () => {
    expect(paymentAmounts('71500', '50/20/20/10')).toEqual(['35750.00', '14300.00', '14300.00', '7150.00'])
    expect(paymentAmounts('71500.01', '70/30')).toEqual(['50050.01', '0.00', '21450.00'])
    expect(paymentAmounts('10', '100')).toEqual(['10.00', '0.00', '0.00'])
  })
  it('does not guess unknown payment conditions', () => {
    expect(paymentAmounts('71500', '')).toEqual([])
    expect(paymentAmounts('NaN', '70/30')).toEqual([])
  })
  it('rounds decimal input before splitting payments, like the Word generator', () => {
    expect(paymentAmounts('1,005', '100')).toEqual(['1.01', '0.00', '0.00'])
    expect(paymentAmounts('71 500,01', '70/30')).toEqual(['50050.01', '0.00', '21450.00'])
    expect(paymentAmounts('0.001', '100')).toEqual([])
    expect(paymentAmounts('1000000000', '100')).toEqual([])
    expect(paymentAmounts('999999999.994', '100')).toEqual([])
  })
})

describe('contract filter from the payment block', () => {
  const templates = [
    { id: 'pickup-quartz', material: 'quartz', kind: 'pickup', payment_schedules: ['70/30'] },
    { id: 'company-quartz', material: 'quartz', kind: 'turnkey', payment_schedules: ['100'] },
    { id: 'preliminary-quartz', material: 'quartz', kind: 'preliminary', payment_schedules: ['50/20/20/10'] }
  ]
  const card = { material_code: 'quartz', delivery_type: 'Самовывоз', templates } as ContractCard
  it('recomputes the template after manual selection of missing terms', () => {
    expect(paymentTemplates(card, '')).toEqual([])
    for (const item of templates) {
      expect(paymentTemplates(card, item.payment_schedules[0]!)).toMatchObject([{ id: item.id, recommended: true }])
    }
  })
})

describe('manager attachment order', () => {
  const source: Attachment[] = [{ id: 'a', name: 'a.jpg' }, { id: 'b', name: 'b.jpg' }]
  const current: SelectedAttachment[] = [{ ...source[1]!, included: true }, { ...source[0]!, included: false }]
  it('retains the manager order and exclusions when a library diagram is replaced', () => {
    const first = reconcileAttachments(current, source, [], { id: 'scheme-1', name: 'one.jpg' })
    const second = reconcileAttachments(first, source, [], { id: 'scheme-2', name: 'two.jpg' })
    expect(second.map(item => [item.id, item.included])).toEqual([['b', true], ['a', false], ['scheme-2', true]])
  })
  it('includes a chosen card diagram once and excludes it when switching to the library', () => {
    const first = reconcileAttachments(current, source, [], source[0])
    expect(first.map(item => item.id)).toEqual(['b', 'a'])
    expect(first[1]).toMatchObject({ role: 'scheme', included: true })
    const second = reconcileAttachments(first, source, [], { id: 'scheme-1', name: 'one.jpg' })
    expect(second.find(item => item.id === 'a')?.included).toBe(false)
  })
  it('keeps the uploaded final drawing when the product choice changes', () => {
    const drawing = { id: 'uploaded', name: 'final.jpg', role: 'executive' }
    const first = reconcileAttachments(current, source, [drawing], { id: 'scheme-1', name: 'one.jpg' })
    const second = reconcileAttachments(first, source, [drawing])
    expect(second.map(item => item.id)).toEqual(['b', 'a', 'uploaded'])
  })
})

describe('contract readiness', () => {
  const form: ContractForm = {
    variant: '1', number: 'TEST', date: '2026-11-16', customer: 'Test customer', phone: '+70000000000',
    address: 'Test address', amount: '71500', scheme: '70/30', method: 'cash', email: '', min_days: 12, max_days: 19,
    passport: '', issued_by: '', issued_date: '', registration: ''
  }
  const selection = {
    template: 'preliminary-acrylic', templateConfirmed: true, product: 'other', schemeId: '',
    attachmentsConfirmed: true, attachments: [{ id: 'a', name: 'a.jpg', included: true }], passportPending: true
  }
  const corporate: ContractTemplate = {
    id: 'company-acrylic', label: 'Company', material: 'acrylic', recommended: true,
    min_days: 12, max_days: 19, kind: 'turnkey', customer_type: 'company',
    available_variants: ['1'], payment_schedules: ['100'], payment_methods: ['bank']
  }
  it('requires manager confirmation even when the template is preselected', () => {
    expect(contractIssues(form, { ...selection, template: 'pickup-quartz', templateConfirmed: false })).toContain('templateApproval')
  })
  it('permits a trial without passport or final drawing', () => {
    expect(contractIssues(form, selection)).toEqual([])
  })
  it('requires the chosen customer, requisites choice and complete passport for an individual', () => {
    expect(contractIssues(form, { ...selection, passportPending: false, customerChosen: false, requisiteChosen: false }))
      .toEqual(expect.arrayContaining(['customerChoice', 'requisiteChoice', 'passport']))
    const complete = { ...form, passport: '0000 000000', issued_by: 'Test issuer', issued_date: '2020-01-02', registration: 'Test registration' }
    expect(contractIssues(complete, { ...selection, passportPending: false, customerChosen: true, requisiteChosen: true })).toEqual([])
    expect(contractIssues({ ...complete, issued_date: '2020-02-31' }, { ...selection, passportPending: false })).toContain('passport')
  })
  it('names invalid dates, reversed deadlines and missing payment choices', () => {
    expect(contractIssues({ ...form, date: '2026-02-30', min_days: 20, max_days: 12, scheme: '', method: '' }, selection))
      .toEqual(expect.arrayContaining(['date', 'days', 'payment', 'method']))
    expect(contractIssues({ ...form, date: '0000-01-01' }, selection)).toContain('date')
  })
  it('requires a diagram only for windowsills and confirms the manager order', () => {
    expect(contractIssues(form, { ...selection, product: 'window', attachmentsConfirmed: false }))
      .toEqual(['baseScheme', 'orderApproval'])
  })
  it('maps only known server errors, including JSON returned as a blob', async () => {
    expect(await contractErrorKey({ data: new Blob([JSON.stringify({ code: 'card_changed' })]) })).toBe('cardChanged')
    expect(await contractErrorKey({ data: { code: 'wrong_stage' } })).toBe('stageChanged')
    expect(await contractErrorKey({ data: { code: 'customer_changed' } })).toBe('customerChanged')
    expect(await contractErrorKey({ data: { code: 'SECRET_TOKEN', error: 'private data' } })).toBe('failed')
    expect(await contractErrorKey({ data: new Blob(['not JSON']) })).toBe('failed')
  })
  it('requests company details and permits only the source payment policy and variant', () => {
    const company: ContractForm = { ...form, ...Object.fromEntries(companyFields.map(key => [key, 'Test'])),
      customer: '', scheme: '100', method: 'bank', company_ogrn: '0'.repeat(13), company_inn: '0'.repeat(10),
      company_kpp: '0'.repeat(9), company_bik: '0'.repeat(9), company_account: '0'.repeat(20), company_corr_account: '0'.repeat(20) }
    const chosen = { ...selection, template: corporate.id, templateMeta: corporate }
    expect(contractIssues(company, chosen)).toEqual([])
    expect(contractIssues({ ...company, variant: '2', scheme: '70/30', method: 'cash' }, chosen))
      .toEqual(expect.arrayContaining(['variant', 'payment', 'method']))
    expect(contractIssues({ ...company, company_director: '' }, chosen)).toContain('company_director')
  })
  it('requires a pickup recipient and asks for a delegate name only when applicable', () => {
    const pickup: ContractTemplate = { ...corporate, id: 'pickup-acrylic', kind: 'pickup', customer_type: 'individual', available_variants: ['1', '2'], payment_schedules: ['70/30', '80/20', '100'], payment_methods: ['cash', 'bank'], pickup_power_of_attorney: true }
    const chosen = { ...selection, template: pickup.id, templateMeta: pickup }
    expect(contractIssues(form, chosen)).toContain('pickupRecipient')
    expect(contractIssues({ ...form, pickup_recipient: 'self' }, chosen)).toEqual([])
    expect(contractIssues({ ...form, pickup_recipient: 'delegate' }, chosen)).toContain('pickupDelegate')
    expect(contractIssues({ ...form, pickup_recipient: 'self', scheme: '50/20/30' }, chosen)).toContain('payment')
  })
  it('updates quartz pickup timing with the chosen variant without asking for an absent power of attorney', () => {
    const pickup: ContractTemplate = { ...corporate, id: 'pickup-quartz', kind: 'pickup', material: 'quartz', customer_type: 'individual', available_variants: ['1', '2'], payment_schedules: ['70/30', '80/20', '100'], payment_methods: ['cash', 'bank'], pickup_power_of_attorney: false, balance_moments: { 1: 'acceptance', 2: 'before_shipment' } }
    expect(contractIssues(form, { ...selection, template: pickup.id, templateMeta: pickup })).toEqual([])
    expect(balanceLabelKey(pickup, '1')).toBe('contracts.pickupBalance')
    expect(balanceLabelKey(pickup, '2')).toBe('contracts.pickupBalanceBeforeShipment')
    expect(balanceLabelKey(corporate, '1')).toBe('contracts.stage2')
  })
})

describe('handoff to the employee computer', () => {
  it('carries selection and employee identity in a loopback fragment', () => {
    const data = { portal: 'demo.bitrix24.ru', employee: 17, cards: [23, 12] }
    const url = new URL(desktopContractUrl(data))
    expect(url.origin + url.pathname).toBe('http://127.0.0.1:3020/contracts-local')
    expect(url.search).toBe('')
    expect(readContractHandoff(url.hash)).toEqual(data)
    expect(readContractHandoff('')).toBeNull()
  })
  it('refuses malformed selections and never treats fragments as destinations', () => {
    for (const hash of ['#cards=1', '#portal=foreign.test&employee=17&cards=1', '#portal=demo.bitrix24.ru&employee=17&cards=1,abc']) {
      expect(() => readContractHandoff(hash)).toThrow()
    }
  })
})
