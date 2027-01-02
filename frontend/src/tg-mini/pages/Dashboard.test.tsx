// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { afterEach, describe, expect, it, vi } from 'vitest'
import type { TgMiniDashboard, TgMiniNode } from '@/types'
import Dashboard from './Dashboard'
import Nodes from './Nodes'

const api = vi.hoisted(() => ({
  getTgDashboard: vi.fn(),
  getTgNodes: vi.fn(),
  activateTgNode: vi.fn(),
  checkTgNodeHealth: vi.fn(),
}))
vi.mock('@/tg-mini/api', () => api)
vi.mock('@/tg-mini/context/TgAuthContext', () => ({
  useTgAuth: () => ({ isAdmin: true, features: { openvpn: true, wireguard: true, awg2: false, awg3: true } }),
}))

const peer = (client_name: string, node_id: number, node_name: string) => ({
  client_name, public_key: client_name, transfer_rx: 1024, transfer_tx: 0, node_id, node_name,
})
const ALL: TgMiniDashboard = {
  nodes: [
    { id: 1, name: 'DE1', online: 1, error: null },
    { id: 2, name: 'LV1', online: 2, error: 'timeout' },
  ],
  total_configs: 5,
  connected_openvpn: 1,
  connected_wireguard: 0,
  total_wireguard_peers: 0,
  connected_amneziawg2: 0,
  total_amneziawg2_peers: 0,
  connected_amneziawg3: 2,
  total_amneziawg3_peers: 9,
  server_ip: null,
  openvpn_clients: [{ common_name: 'carol', bytes_received: 1, bytes_sent: 1, node_id: 2, node_name: 'LV1' }],
  wireguard_peers: [],
  amneziawg2_peers: [],
  amneziawg3_peers: [peer('alice', 1, 'DE1'), peer('eve', 2, 'LV1')],
  timestamp: '2027-01-02T12:00:00',
}

afterEach(() => {
  cleanup()
  vi.clearAllMocks()
})

describe('Mini App: кто в сети', () => {
  it('показывает клиентов AWG 3.1 и OpenVPN на всех и на выбранных узлах', async () => {
    api.getTgDashboard.mockResolvedValue(ALL)
    render(<MemoryRouter><Dashboard /></MemoryRouter>)
    for (const name of ['alice', 'eve', 'carol']) expect(await screen.findByText(name)).toBeTruthy()
    expect(api.getTgDashboard).toHaveBeenLastCalledWith([])
    expect(screen.getByText('Не ответили: LV1')).toBeTruthy()
    const nodes = within(screen.getByRole('group', { name: 'Узлы' }))
    expect(nodes.getByRole('button', { name: 'Все узлы 3' }).getAttribute('aria-pressed')).toBe('true')

    api.getTgDashboard.mockResolvedValue({
      ...ALL, connected_openvpn: 0, openvpn_clients: [], connected_amneziawg3: 1, amneziawg3_peers: [peer('alice', 1, 'DE1')],
    })
    fireEvent.click(nodes.getByRole('button', { name: 'DE1 1' }))
    await waitFor(() => expect(screen.queryByText('eve')).toBeNull())
    expect(api.getTgDashboard).toHaveBeenLastCalledWith([1])
    expect(screen.getByText('alice')).toBeTruthy()
    fireEvent.click(nodes.getByRole('button', { name: 'LV1 2' })) // выбраны все - это снова «Все узлы»
    await waitFor(() => expect(api.getTgDashboard).toHaveBeenLastCalledWith([]))
  })
})

describe('Mini App: карточка RU-прокси', () => {
  it('показывает адреса, порты, узел, пинг и потери', async () => {
    const proxy: TgMiniNode = {
      id: 3, name: 'RU3_DE1', host: 'ru3.example.com', port: 9101, status: 'online', is_local: false, transport: 'mtls',
      mtls_enabled: true, node_kind: 'proxy', is_active: false, metadata: {},
      proxy: {
        addresses: ['ru3.example.com', '192.0.2.3'], ports: '6100–6106', target_name: 'DE1', latency_ms: 41.5,
        loss: { avg: 1.5, max: 4, last: 0 },
      },
    }
    api.getTgNodes.mockResolvedValue({ active_node_id: 1, nodes: [proxy] })
    render(<MemoryRouter><Nodes /></MemoryRouter>)
    for (const text of ['RU3_DE1', 'ru3.example.com', '192.0.2.3', '6100–6106', 'DE1', '42 мс', '1.5% (макс. 4%)'])
      expect(await screen.findByText(text)).toBeTruthy()
    expect(screen.queryByRole('button', { name: 'Сделать активным' })).toBeNull()
  })
})
