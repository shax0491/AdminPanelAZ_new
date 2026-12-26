import { describe, expect, it } from 'vitest'
import type { VisibleVpnProfilesPolicy } from '@/types'
import {
  isVpnTypeEnabled,
  isVpnTypeVisibleInPolicy,
  protocolFiltersForPolicy,
} from '@/tg-mini/lib/vpnVisibility'

const openvpnOnly: VisibleVpnProfilesPolicy = {
  routes: ['az', 'vpn'],
  protocols: ['openvpn'],
  openvpn_groups: ['udp'],
}

describe('vpnVisibility', () => {
  it('hides wireguard and awg2 when policy is openvpn-only', () => {
    expect(isVpnTypeVisibleInPolicy('openvpn', openvpnOnly, false)).toBe(true)
    expect(isVpnTypeVisibleInPolicy('wireguard', openvpnOnly, false)).toBe(false)
    expect(isVpnTypeVisibleInPolicy('amneziawg2', openvpnOnly, false)).toBe(false)
  })

  it('admin bypasses policy', () => {
    expect(isVpnTypeVisibleInPolicy('wireguard', openvpnOnly, true)).toBe(true)
    expect(protocolFiltersForPolicy(openvpnOnly, true)).toEqual([
      'all',
      'openvpn',
      'wireguard',
      'amneziawg2',
      'amneziawg3',
    ])
  })

  it('выключенные модули прячут AWG 1.5 и AWG 2', () => {
    const features = { openvpn: true, wireguard: false, amneziawg: false, awg2: false, awg3: true }
    const types = ['openvpn', 'wireguard', 'amneziawg2', 'amneziawg3']
    expect(types.filter((type) => isVpnTypeEnabled(type, features))).toEqual(['openvpn', 'amneziawg3'])
    expect(isVpnTypeEnabled('wireguard', { ...features, amneziawg: true })).toBe(true)
  })

  it('builds protocol chips from policy', () => {
    expect(protocolFiltersForPolicy(openvpnOnly, false)).toEqual(['all', 'openvpn'])
  })
})
