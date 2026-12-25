// @vitest-environment jsdom
import { cleanup, render, screen } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { getProxyNodeStatus } from '@/api/client'
import type { Node } from '@/types'
import ProxyNodePanel from './ProxyNodePanel'

const notify = vi.hoisted(() => ({ success: vi.fn(), error: vi.fn() }))
vi.mock('@/context/NotificationContext', () => ({ useNotifications: () => notify }))
vi.mock('@/api/client', () => ({
  ApiError: class extends Error {},
  getProxyNodeStatus: vi.fn(),
  putProxyDestination: vi.fn(),
  putProxyNodeStatus: vi.fn(),
}))

afterEach(cleanup)
const relay = { id: 13, name: 'RU3_DE4', node_kind: 'proxy' } as Node

describe('ProxyNodePanel', () => {
  it('прокси на nftables: правила активны, без предупреждения про proxy.sh', async () => {
    vi.mocked(getProxyNodeStatus).mockResolvedValue({
      installed: true,
      destination_ip: '203.0.113.10',
      backend: 'nftables',
      rules: [{ proto: 'udp', port: '6506', to: '203.0.113.10:51821' }],
    })
    render(<ProxyNodePanel node={relay} />)
    expect(await screen.findByText('Правила активны: nftables')).toBeTruthy()
    expect(screen.getByText('udp 6506 → 203.0.113.10:51821')).toBeTruthy()
    expect(document.body.textContent).not.toMatch(/proxy\.sh|iptables/)
  })

  it('старый агент без backend и сервер без правил', async () => {
    vi.mocked(getProxyNodeStatus).mockResolvedValueOnce({ installed: true, destination_ip: '203.0.113.10' })
    render(<ProxyNodePanel node={relay} />)
    expect(await screen.findByText('Правила активны: iptables')).toBeTruthy()
    cleanup()
    vi.mocked(getProxyNodeStatus).mockResolvedValueOnce({ installed: false })
    render(<ProxyNodePanel node={relay} />)
    expect(await screen.findByText('На сервере нет правил проброса на VPN-узел')).toBeTruthy()
  })
})
