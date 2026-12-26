import { describe, expect, it } from 'vitest'
import { applyKeeneticTarget, isRouteCardEnabled } from './RouteResultsPanel'

const SAMPLE = 'ipv6 route fd00:30::/64 fd29:7::1 auto\nipv6 route 2001:db8::/32 fd29:7::1 auto\nsystem configuration save'

describe('applyKeeneticTarget', () => {
  it('без цели оставляет файл как есть', () => {
    expect(applyKeeneticTarget(SAMPLE, '')).toBe(SAMPLE)
  })
  it('подставляет интерфейс вместо шлюза и не трогает сохранение', () => {
    expect(applyKeeneticTarget(SAMPLE, 'Wireguard0')).toBe(
      'ipv6 route fd00:30::/64 Wireguard0 auto\nipv6 route 2001:db8::/32 Wireguard0 auto\nsystem configuration save',
    )
  })
})

describe('isRouteCardEnabled', () => {
  const KEYS = [
    'keenetic_wg', 'mikrotik_wg', 'tplink_ovpn', 'tplink_wg', 'keenetic_awg2', 'mikrotik_awg2',
    'keenetic_awg3', 'mikrotik_awg3', 'keenetic_wg6', 'keenetic_awg2_6', 'keenetic_awg3_6', 'mikrotik_wg6',
  ]
  const visible = (off: string[]) => KEYS.filter((key) => isRouteCardEnabled(key, (feature) => !off.includes(feature)))

  it('без WireGuard, AWG 1.5 и AWG 2 остаются только OpenVPN и AWG 3', () => {
    expect(visible(['wireguard', 'amneziawg', 'awg2'])).toEqual(['tplink_ovpn', 'keenetic_awg3', 'mikrotik_awg3', 'keenetic_awg3_6'])
  })
  it('при включении всё возвращается', () => {
    expect(visible([])).toEqual(KEYS)
  })
  it('с одним AWG 1.5 карточки K и M остаются, а TP-Link WireGuard нет', () => {
    const keys = visible(['wireguard'])
    expect(keys).toContain('keenetic_wg')
    expect(keys).toContain('mikrotik_wg')
    expect(keys).not.toContain('tplink_wg')
  })
})
