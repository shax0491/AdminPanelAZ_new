import type { AddressKind, AddressOrder } from '@/api/subscriptions'

export const ADDRESS_ORDERS: { value: AddressOrder; label: string }[] = [
  { value: 'domain', label: 'Прямой домен → Прямой IP → RU-реле' },
  { value: 'ip', label: 'Прямой IP → Прямой домен → RU-реле' },
  { value: 'relay', label: 'RU-реле → Прямой домен → Прямой IP' },
]

export const ADDRESS_KIND_LABEL: Record<AddressKind, string> = { domain: 'Домен', ip: 'IP', relay: 'RU-реле' }
