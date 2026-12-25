// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { updateFeatureToggles } from '@/api/client'
import Ipv6ModeCard from './Ipv6ModeCard'

const modules = vi.hoisted(() => ({ features: {} as Record<string, boolean>, refresh: vi.fn() }))
vi.mock('@/context/FeatureModulesContext', () => ({ useFeatureModules: () => modules }))
vi.mock('@/context/NotificationContext', () => ({ useNotifications: () => ({ success: vi.fn(), error: vi.fn() }) }))
vi.mock('@/api/client', () => ({ ApiError: class extends Error {}, updateFeatureToggles: vi.fn().mockResolvedValue({}) }))

afterEach(cleanup)

describe('Ipv6ModeCard', () => {
  it.each([
    [{}, 'Выкл - только IPv4', true],
    [{ ipv6_ui: true }, 'Вкл', false],
  ])('%o: сохраняет обратное состояние и сразу перечитывает модули', async (features, text, next) => {
    modules.features = features as Record<string, boolean>
    modules.refresh.mockClear()
    render(<Ipv6ModeCard />)
    expect(screen.getByText(`Режим IPv6 (Dual-Stack) в панели: ${text}`)).toBeTruthy()
    fireEvent.click(screen.getByRole('switch'))
    await waitFor(() => expect(modules.refresh).toHaveBeenCalledTimes(1))
    expect(updateFeatureToggles).toHaveBeenLastCalledWith({ ipv6_ui: next })
  })
})
