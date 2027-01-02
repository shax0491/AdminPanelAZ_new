import { apiFetch, apiFetchResponse } from './http'

export interface SubscriptionItem {
  config_id: number
  kind: string
}

/** Автоподбор: профили этих видов у клиента с этим именем на всех узлах, включая будущие. */
export interface SubscriptionAuto {
  client_name: string
  kinds: string[]
}

/** Что идёт первым; остальные виды следом. */
export type AddressOrder = 'domain' | 'ip' | 'relay'
export type AddressKind = AddressOrder

/** Какие входы отдавать приложению. */
export type AddressMode = 'both' | 'direct' | 'relay'

/** Своё у узла: пустой mode - как во всей подписке, without - ключи убранных RU-прокси. */
export interface NodeAddresses {
  mode: AddressMode | ''
  without: string[]
}

export interface SubscriptionNode {
  id: number
  name: string
  direct: { address: string; kind: AddressKind }[]
  relays: { key: string; name: string; status: string | null; addresses: string[] }[]
}

export interface Subscription {
  id: number
  name: string
  enabled: boolean
  state: 'active' | 'disabled' | 'expired'
  expires_at: string | null
  created_at: string | null
  last_access_at: string | null
  last_client: string | null
  /** null: не задан публичный адрес или ссылку нечем расшифровать. */
  url: string | null
  items: SubscriptionItem[]
  auto: SubscriptionAuto | null
  /** Узлы, которые автоподбор не берёт. */
  excluded_nodes: number[]
  /** Порядок узлов в списке; не названные здесь идут следом. */
  node_order: number[]
  /** Пусто: как в настройках подписок. */
  address_order: AddressOrder | ''
  address_mode: AddressMode
  /** По номеру узла. */
  node_addresses: Record<string, NodeAddresses>
  /** Вручную выбранные и подобранные вместе. */
  profile_count: number
}

export interface SubscriptionCandidate {
  config_id: number
  node_id: number
  node: string
  client_name: string
  kinds: { kind: string; label: string }[]
}

export interface SubscriptionPreview {
  profiles: {
    id: string
    name: string
    country: string | null
    route: 'split' | 'full'
    /** В порядке попыток приложения. */
    addresses: { address: string; kind: AddressKind; relay?: string }[]
  }[]
  unavailable: number
}

export interface SubscriptionSettings {
  enabled: boolean
  base_url: string
  effective_base_url: string
  update_hours: number
  address_order: AddressOrder
  install_command: string
  check: { state: string; ok: boolean; message: string; base_url: string; checked_at: string; count: number } | null
}

export type SubscriptionInput = Partial<
  Pick<Subscription, 'name' | 'enabled' | 'expires_at' | 'items' | 'auto' | 'excluded_nodes' | 'node_order' | 'address_order' | 'address_mode' | 'node_addresses'>
>

export const getSubscriptions = () => apiFetch<Subscription[]>('/subscriptions')
export const getSubscriptionCandidates = () => apiFetch<SubscriptionCandidate[]>('/subscriptions/candidates')
export const getSubscriptionNodes = () => apiFetch<SubscriptionNode[]>('/subscriptions/nodes')
export const getSubscriptionPreview = (id: number) => apiFetch<SubscriptionPreview>(`/subscriptions/${id}/preview`)
export const createSubscription = (data: SubscriptionInput) =>
  apiFetch<Subscription>('/subscriptions', { method: 'POST', body: JSON.stringify(data) })
export const updateSubscription = (id: number, data: SubscriptionInput) =>
  apiFetch<Subscription>(`/subscriptions/${id}`, { method: 'PATCH', body: JSON.stringify(data) })
export const deleteSubscription = (id: number) => apiFetch<void>(`/subscriptions/${id}`, { method: 'DELETE' })
export const rotateSubscription = (id: number) =>
  apiFetch<Subscription>(`/subscriptions/${id}/rotate`, { method: 'POST' })
export const getSubscriptionQr = async (id: number) =>
  (await apiFetchResponse(`/subscriptions/${id}/qr`)).blob()

export const getSubscriptionSettings = () => apiFetch<SubscriptionSettings>('/settings/subscriptions')
export const updateSubscriptionSettings = (data: {
  base_url?: string
  update_hours?: number
  address_order?: AddressOrder
}) =>
  apiFetch<SubscriptionSettings>('/settings/subscriptions', { method: 'PUT', body: JSON.stringify(data) })
export const checkSubscriptionRoute = () =>
  apiFetch<SubscriptionSettings>('/settings/subscriptions/check', { method: 'POST' })
