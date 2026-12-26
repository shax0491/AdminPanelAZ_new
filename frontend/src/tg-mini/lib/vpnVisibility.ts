import type { VisibleVpnProfilesPolicy } from '@/types'
import type { ProtocolFilter } from '@/tg-mini/components/MiniListToolbar'

/** Match panel useVisibleTabs / can_create_vpn_type for Mini App catalog. */
export function isVpnTypeVisibleInPolicy(
  vpnType: string,
  policy: VisibleVpnProfilesPolicy | null | undefined,
  isAdmin: boolean,
): boolean {
  if (isAdmin || !policy) return true
  const protocols = policy.protocols ?? []
  if (vpnType === 'openvpn') {
    return protocols.includes('openvpn') && (policy.openvpn_groups?.length ?? 0) > 0
  }
  if (vpnType === 'wireguard') {
    return protocols.includes('wireguard') || protocols.includes('amneziawg')
  }
  if (vpnType === 'amneziawg2') {
    return protocols.includes('amneziawg2')
  }
  if (vpnType === 'amneziawg3') {
    return protocols.includes('amneziawg3')
  }
  return false
}

/** Протокол включён в «Модулях» панели; значения по умолчанию те же, что на страницах конфигов. */
export function isVpnTypeEnabled(vpnType: string, features: Record<string, boolean>): boolean {
  if (vpnType === 'openvpn') return features.openvpn ?? true
  if (vpnType === 'wireguard') return (features.wireguard ?? true) || (features.amneziawg ?? true)
  if (vpnType === 'amneziawg2') return Boolean(features.awg2)
  if (vpnType === 'amneziawg3') return Boolean(features.awg3)
  return true
}

export function protocolFiltersForPolicy(
  policy: VisibleVpnProfilesPolicy | null | undefined,
  isAdmin: boolean,
): ProtocolFilter[] {
  const options: ProtocolFilter[] = ['all']
  if (isVpnTypeVisibleInPolicy('openvpn', policy, isAdmin)) options.push('openvpn')
  if (isVpnTypeVisibleInPolicy('wireguard', policy, isAdmin)) options.push('wireguard')
  if (isVpnTypeVisibleInPolicy('amneziawg2', policy, isAdmin)) options.push('amneziawg2')
  if (isVpnTypeVisibleInPolicy('amneziawg3', policy, isAdmin)) options.push('amneziawg3')
  return options
}
