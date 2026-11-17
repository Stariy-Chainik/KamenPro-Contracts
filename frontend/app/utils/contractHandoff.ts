import { CONTRACT_LOCAL_ORIGIN } from '../../shared/utils/contractEmbed'
import { cardIdentifier } from './contracts'

export interface ContractHandoff {
  portal: string
  employee: number
  cards: number[]
}

export function desktopContractUrl(selection: ContractHandoff) {
  const fragment = new URLSearchParams({
    portal: selection.portal, employee: String(selection.employee), cards: selection.cards.join(',')
  })
  return `${CONTRACT_LOCAL_ORIGIN}/contracts-local#${fragment}`
}

export function readContractHandoff(fragment: string): ContractHandoff | null {
  if (!fragment) return null
  const params = new URLSearchParams(fragment.replace(/^#/, ''))
  const employee = cardIdentifier(params.get('employee') ?? '')
  const portal = params.get('portal') ?? ''
  const ids = (params.get('cards') ?? '').split(',').map(cardIdentifier)
  if (!employee || !/^[a-z0-9.-]+\.bitrix24\.[a-z]{2,}$/.test(portal)
    || !ids.length || ids.some(id => id === null)) throw new Error('Invalid selection')
  return { portal, employee, cards: [...new Set(ids as number[])] }
}
