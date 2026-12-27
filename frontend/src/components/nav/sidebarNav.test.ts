import { describe, expect, it } from 'vitest'
import { SIDEBAR_NAV, getVisibleSidebarNav } from './sidebarNav'

const paths = (id: string) => SIDEBAR_NAV.groups.find((group) => group.id === id)?.items.map((item) => item.to)

describe('sidebarNav', () => {
  it('держит страницы форка в «Протоколах»', () => {
    expect(paths('network')).toEqual(['/nodes', '/proxy', '/routing'])
    expect(paths('protocols')).toEqual([
      '/protocols/antizapret',
      '/protocols/openvpn',
      '/protocols/warper',
      '/warp-geo',
      '/mtproxy',
      '/failover',
    ])
  })

  it('не показывает админские пункты пользователю', () => {
    const nav = getVisibleSidebarNav('user', () => true)
    expect(nav.groups).toEqual([])
    expect(nav.footer).toBeNull()
  })

  it('прячет страницы выключенных модулей', () => {
    const nav = getVisibleSidebarNav('admin', (key) => key === 'mtproxy')
    expect(nav.groups.map((group) => group.items.map((item) => item.to))).toEqual([['/mtproxy']])
  })
})
