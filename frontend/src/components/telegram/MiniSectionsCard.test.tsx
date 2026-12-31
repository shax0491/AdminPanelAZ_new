// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, expect, it, vi } from 'vitest'
import MiniSectionsCard from '@/components/telegram/MiniSectionsCard'

const api = vi.hoisted(() => ({ getMiniSections: vi.fn(), saveMiniSections: vi.fn() }))
vi.mock('@/api/miniSections', () => api)
afterEach(cleanup)

it('сохраняет скрытые разделы и сообщает об этом', async () => {
  const sections = [
    { key: 'subscriptions', label: 'Подписки', visible: true },
    { key: 'cidr', label: 'CIDR', visible: false },
  ]
  api.getMiniSections.mockResolvedValue({ sections })
  api.saveMiniSections.mockResolvedValue({ sections: sections.map((item) => ({ ...item, visible: true })) })
  const onSaved = vi.fn()
  render(<MiniSectionsCard onSaved={onSaved} />)
  fireEvent.click(await screen.findByRole('switch', { name: 'Показывать раздел «CIDR»' }))
  await waitFor(() => expect(onSaved).toHaveBeenCalled())
  expect(api.saveMiniSections).toHaveBeenCalledWith([])

  api.saveMiniSections.mockRejectedValue(new Error('нет связи'))
  fireEvent.click(screen.getByRole('switch', { name: 'Показывать раздел «Подписки»' }))
  expect((await screen.findByRole('alert')).textContent).toBe('нет связи')
  expect(api.saveMiniSections).toHaveBeenLastCalledWith(['subscriptions'])
  expect(onSaved).toHaveBeenCalledTimes(1)
})
