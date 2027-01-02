import type { AddressKind, AddressMode, AddressOrder, NodeAddresses, SubscriptionNode } from '@/api/subscriptions'

export const ADDRESS_ORDERS: { value: AddressOrder; label: string }[] = [
  { value: 'domain', label: 'Сначала прямой: домен → IP → RU-прокси' },
  { value: 'ip', label: 'Сначала прямой: IP → домен → RU-прокси' },
  { value: 'relay', label: 'Сначала RU-прокси → домен → IP' },
]

export const ADDRESS_KIND_LABEL: Record<AddressKind, string> = { domain: 'Домен', ip: 'IP', relay: 'RU-прокси' }

export const ADDRESS_MODES: { value: AddressMode; label: string }[] = [
  { value: 'both', label: 'Прямой + RU-прокси' },
  { value: 'direct', label: 'Только прямой' },
  { value: 'relay', label: 'Только RU-прокси' },
]

/** «прямой + ru3»: какие входы узла попадут в приложение. */
export function entriesSummary(node: SubscriptionNode | undefined, common: AddressMode, own?: NodeAddresses) {
  const mode = own?.mode || common
  const relays = mode === 'direct' ? [] : (node?.relays ?? []).filter(({ key }) => !own?.without.includes(key))
  return [...(mode === 'relay' ? [] : ['прямой']), ...relays.map(({ name }) => name)].join(' + ')
}
