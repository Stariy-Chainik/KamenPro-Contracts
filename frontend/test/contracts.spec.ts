import { describe, expect, it } from 'vitest'
import { paymentAmounts } from '../app/utils/contracts'

describe('contract payment preview', () => {
  it('shows all payment stages and keeps kopecks', () => {
    expect(paymentAmounts('71500', '50/20/30')).toEqual(['35750.00', '14300.00', '21450.00'])
    expect(paymentAmounts('71500.01', '70/30')).toEqual(['50050.01', '0.00', '21450.00'])
    expect(paymentAmounts('10', '100')).toEqual(['10.00', '0.00', '0.00'])
  })
  it('does not guess unknown payment conditions', () => {
    expect(paymentAmounts('71500', '')).toEqual([])
    expect(paymentAmounts('NaN', '70/30')).toEqual([])
  })
})
