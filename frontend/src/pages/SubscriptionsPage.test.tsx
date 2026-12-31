// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import type { Subscription, SubscriptionSettings } from '@/api/subscriptions'
import SubscriptionsTab from '@/components/settings/SubscriptionsTab'
import SubscriptionsPage from './SubscriptionsPage'

const api = vi.hoisted(() => ({
  getSubscriptions: vi.fn(),
  getSubscriptionCandidates: vi.fn(),
  getSubscriptionPreview: vi.fn(),
  getSubscriptionQr: vi.fn(),
  createSubscription: vi.fn(),
  updateSubscription: vi.fn(),
  deleteSubscription: vi.fn(),
  rotateSubscription: vi.fn(),
  getSubscriptionSettings: vi.fn(),
  updateSubscriptionSettings: vi.fn(),
  checkSubscriptionRoute: vi.fn(),
}))
const toggles = vi.hoisted(() => ({ updateFeatureToggles: vi.fn(), refresh: vi.fn() }))
const notify = vi.hoisted(() => ({ success: vi.fn(), error: vi.fn() }))
vi.mock('@/api/subscriptions', () => api)
vi.mock('@/api/client', () => ({ updateFeatureToggles: toggles.updateFeatureToggles }))
vi.mock('@/context/NotificationContext', () => ({ useNotifications: () => notify }))
vi.mock('@/context/FeatureModulesContext', () => ({ useFeatureModules: () => ({ refresh: toggles.refresh }) }))

const SUB: Subscription = {
  id: 1,
  name: 'Мой Fold',
  enabled: true,
  state: 'active',
  expires_at: null,
  created_at: null,
  last_access_at: null,
  last_client: null,
  url: 'https://sub.example.com/sub/token-one',
  items: [{ config_id: 10, kind: 'amneziawg3:antizapret' }],
  auto: null,
  excluded_nodes: [],
  node_order: [],
  address_order: '',
  profile_count: 1,
}
const SETTINGS: SubscriptionSettings = {
  enabled: true,
  base_url: '',
  effective_base_url: 'https://sub.example.com',
  update_hours: 12,
  address_order: 'domain',
  install_command: 'sudo bash /opt/x/scripts/nginx-setup-sub.sh sub.example.com',
  check: null,
}

beforeEach(() => {
  URL.createObjectURL = vi.fn(() => 'blob:qr')
  URL.revokeObjectURL = vi.fn()
  api.getSubscriptions.mockResolvedValue([SUB])
  api.getSubscriptionCandidates.mockResolvedValue([
    { config_id: 10, node_id: 1, node: 'DE1', client_name: 'ivan', kinds: [{ kind: 'amneziawg3:antizapret', label: 'AWG 3.1 AZ' }] },
    { config_id: 20, node_id: 2, node: 'LV1', client_name: 'ivan', kinds: [{ kind: 'openvpn:vpn', label: 'OpenVPN VPN' }] },
  ])
  api.getSubscriptionPreview.mockResolvedValue({ profiles: [], unavailable: 1 })
  api.getSubscriptionQr.mockResolvedValue(new Blob())
})
afterEach(() => {
  cleanup()
  vi.clearAllMocks()
})

const page = (node: React.ReactNode) => render(<MemoryRouter>{node}</MemoryRouter>)

describe('SubscriptionsPage', () => {
  it('создаёт подписку из выбранных профилей и сразу показывает QR', async () => {
    api.createSubscription.mockResolvedValue({ ...SUB, id: 2, name: 'ПК' })
    page(<SubscriptionsPage />)
    fireEvent.click(await screen.findByRole('button', { name: /Создать подписку/ }))
    const dialog = await screen.findByRole('dialog')
    expect((within(dialog).getByRole('button', { name: 'Создать' }) as HTMLButtonElement).disabled).toBe(true)
    fireEvent.change(within(dialog).getByLabelText('Название'), { target: { value: 'ПК' } })
    fireEvent.click(await within(dialog).findByRole('button', { name: /ivan/ }))
    fireEvent.click(within(dialog).getByRole('button', { name: 'OpenVPN VPN' }))
    fireEvent.click(within(dialog).getByRole('button', { name: 'Создать' }))
    await waitFor(() =>
      expect(api.createSubscription).toHaveBeenCalledWith({
        name: 'ПК',
        items: [{ config_id: 20, kind: 'openvpn:vpn' }],
        auto: null,
        expires_at: null,
        excluded_nodes: [],
        node_order: [],
        address_order: '',
      }),
    )
    expect(await screen.findByAltText('QR-код ссылки подписки')).toBeTruthy()
    expect(await screen.findByText(/Приложение оставит у себя прежние/)).toBeTruthy()
  })

  it('включает автоподбор по уже выбранному и возвращает выбор при выключении', async () => {
    api.updateSubscription.mockResolvedValue({ ...SUB, auto: { client_name: 'ivan', kinds: ['amneziawg3:antizapret'] } })
    page(<SubscriptionsPage />)
    fireEvent.click(await screen.findByRole('button', { name: /Изменить/ }))
    const dialog = await screen.findByRole('dialog')
    const toggle = within(dialog).getByRole('switch', { name: 'Добавлять новые узлы автоматически' }) as HTMLButtonElement
    await waitFor(() => expect(toggle.disabled).toBe(false))
    fireEvent.click(toggle)
    expect(within(dialog).getByRole('button', { name: 'Исключить узел DE1' })).toBeTruthy()
    fireEvent.click(toggle)
    expect(within(dialog).getByText('выбрано: 1')).toBeTruthy()
    fireEvent.click(toggle)
    fireEvent.click(within(dialog).getByRole('button', { name: 'Сохранить' }))
    await waitFor(() =>
      expect(api.updateSubscription).toHaveBeenCalledWith(1, {
        name: 'Мой Fold',
        items: [],
        auto: { client_name: 'ivan', kinds: ['amneziawg3:antizapret'] },
        expires_at: null,
        excluded_nodes: [],
        node_order: [],
        address_order: '',
      }),
    )
    expect(await screen.findByText(/новые узлы сами/)).toBeTruthy()
  })

  it('не прячет профили, которые уже даёт автоподбор', async () => {
    const kinds = [
      { kind: 'amneziawg3:antizapret', label: 'AWG 3.1 AZ' },
      { kind: 'amneziawg3:vpn', label: 'AWG 3.1 VPN' },
    ]
    api.getSubscriptionCandidates.mockResolvedValue(
      ['DE1', 'DE2', 'DE4', 'LV1'].map((node, index) => ({ config_id: index + 1, node_id: index + 1, node, client_name: 'fold', kinds })),
    )
    const auto = { client_name: 'fold', kinds: ['amneziawg3:antizapret'] }
    api.getSubscriptions.mockResolvedValue([{ ...SUB, items: [], auto }])
    api.updateSubscription.mockResolvedValue({ ...SUB, auto })
    page(<SubscriptionsPage />)
    fireEvent.click(await screen.findByRole('button', { name: /Изменить/ }))
    const dialog = await screen.findByRole('dialog')
    const covered = (await within(dialog).findAllByRole('button', { name: 'AWG 3.1 AZ · авто' })) as HTMLButtonElement[]
    expect(covered.map((chip) => [chip.disabled, chip.getAttribute('aria-pressed')])).toEqual(Array(4).fill([true, 'true']))
    expect(within(dialog).getAllByRole('button', { name: 'AWG 3.1 VPN', pressed: false })).toHaveLength(5) // 4 узла и вид в автоподборе
    expect(within(dialog).getByText('выбрано 4 из 8')).toBeTruthy()
    expect(within(dialog).getByText('выбрано: 4')).toBeTruthy()

    fireEvent.click(within(dialog).getByRole('button', { name: 'Выбрать все' }))
    expect(within(dialog).getByText('выбрано: 8')).toBeTruthy()
    fireEvent.click(within(dialog).getByRole('button', { name: 'Снять' }))
    fireEvent.click(within(dialog).getByRole('button', { name: 'Выбрать узел LV1' }))
    expect(within(dialog).getByText('выбрано: 5')).toBeTruthy()
    fireEvent.click(within(dialog).getByRole('button', { name: 'Сохранить' }))
    await waitFor(() =>
      expect(api.updateSubscription).toHaveBeenCalledWith(
        1,
        expect.objectContaining({ auto, items: [{ config_id: 4, kind: 'amneziawg3:vpn' }] }), // автоподбор в ручной выбор не попадает
      ),
    )
  })

  it('исключает узел из автоподбора, меняет порядок узлов и адресов', async () => {
    const auto = { client_name: 'ivan', kinds: ['amneziawg3:antizapret', 'openvpn:vpn'] }
    const saved = { ...SUB, items: [], auto, node_order: [2, 1] }
    api.getSubscriptions.mockResolvedValue([saved])
    api.updateSubscription.mockResolvedValue({ ...saved, excluded_nodes: [1] })
    page(<SubscriptionsPage />)
    fireEvent.click(await screen.findByRole('button', { name: /Изменить/ }))
    const dialog = await screen.findByRole('dialog')
    const order = () => within(dialog).getAllByRole('button', { name: /: выше$/ }).map((b) => b.getAttribute('aria-label'))
    await waitFor(() => expect(order()).toEqual(['LV1: выше', 'DE1: выше']))
    fireEvent.click(within(dialog).getByRole('button', { name: 'DE1: выше' }))
    expect(order()).toEqual(['DE1: выше', 'LV1: выше'])
    fireEvent.click(within(dialog).getByRole('button', { name: 'Исключить узел DE1' }))
    expect(order()).toEqual(['LV1: выше'])
    fireEvent.click(within(dialog).getByRole('button', { name: 'Вернуть узел DE1' }))
    fireEvent.click(within(dialog).getByRole('button', { name: 'Исключить узел DE1' }))
    fireEvent.click(within(dialog).getByRole('button', { name: 'Сохранить' }))
    await waitFor(() =>
      expect(api.updateSubscription).toHaveBeenCalledWith(
        1,
        expect.objectContaining({ auto, excluded_nodes: [1], node_order: [1, 2], address_order: '' }),
      ),
    )
    expect(await screen.findByText(/исключено узлов: 1/)).toBeTruthy()
  })

  it('в ручном выборе снимает и ставит узел целиком', async () => {
    page(<SubscriptionsPage />)
    fireEvent.click(await screen.findByRole('button', { name: /Изменить/ }))
    const dialog = await screen.findByRole('dialog')
    fireEvent.click(await within(dialog).findByRole('button', { name: 'Снять узел DE1' }))
    expect(within(dialog).getByText('выбрано: 0')).toBeTruthy()
    fireEvent.click(within(dialog).getByRole('button', { name: 'Выбрать узел LV1' }))
    fireEvent.click(within(dialog).getByRole('button', { name: 'AWG 3.1 AZ на всех узлах' }))
    expect(within(dialog).getByText('выбрано: 2')).toBeTruthy()
  })

  it('показывает адреса профиля по порядку и с пояснением', async () => {
    api.getSubscriptionPreview.mockResolvedValue({
      profiles: [
        {
          id: 'a',
          name: 'DE1 AWG 3.1 AZ',
          country: 'DE',
          route: 'split',
          addresses: [
            { address: 'de1.example.com:51905', kind: 'domain' },
            { address: 'ru3.example.com:6106', kind: 'relay' },
          ],
        },
      ],
      unavailable: 0,
    })
    page(<SubscriptionsPage />)
    fireEvent.click(await screen.findByRole('button', { name: /QR и состав/ }))
    const list = await screen.findByRole('list', { name: 'Адреса DE1 AWG 3.1 AZ' })
    expect(within(list).getAllByRole('listitem').map((row) => row.textContent)).toEqual([
      'Доменde1.example.com:51905',
      'RU-релеru3.example.com:6106',
    ])
  })

  it('перевыпускает ссылку только после подтверждения', async () => {
    api.rotateSubscription.mockResolvedValue({ ...SUB, url: 'https://sub.example.com/sub/token-two' })
    page(<SubscriptionsPage />)
    fireEvent.click(await screen.findByRole('button', { name: /Перевыпустить ссылку/ }))
    expect(api.rotateSubscription).not.toHaveBeenCalled()
    fireEvent.click(within(await screen.findByRole('dialog')).getByRole('button', { name: 'Перевыпустить' }))
    await waitFor(() => expect(api.rotateSubscription).toHaveBeenCalledWith(1))
  })
})

describe('SubscriptionsTab', () => {
  it('при включении проверяет маршрут и показывает команду, если его нет', async () => {
    api.getSubscriptionSettings.mockResolvedValue({ ...SETTINGS, enabled: false })
    toggles.updateFeatureToggles.mockResolvedValue({})
    api.checkSubscriptionRoute.mockResolvedValue({
      ...SETTINGS,
      check: { state: 'no_route', ok: false, message: 'нет маршрута', base_url: '', checked_at: '2026-12-31T00:00:00Z', count: 1 },
    })
    page(<SubscriptionsTab />)
    expect(screen.queryByText(/nginx-setup-sub/)).toBeNull()
    fireEvent.click(await screen.findByRole('switch', { name: 'Включить подписки' }))
    expect((await screen.findByText(SETTINGS.install_command)).closest('details')?.open).toBe(true)
    expect(toggles.updateFeatureToggles).toHaveBeenCalledWith({ subscriptions: true })
    expect(toggles.refresh).toHaveBeenCalled()
  })

  it('держит команду под рукой, но не раскрывает её, когда дело в DNS', async () => {
    api.getSubscriptionSettings.mockResolvedValue({
      ...SETTINGS,
      check: { state: 'unreachable', ok: false, message: 'нет ответа', base_url: '', checked_at: '2026-12-31T00:00:00Z', count: 3 },
    })
    page(<SubscriptionsTab />)
    expect(await screen.findByText('нет ответа')).toBeTruthy()
    expect(screen.getByText(SETTINGS.install_command).closest('details')?.open).toBe(false)
  })
})
