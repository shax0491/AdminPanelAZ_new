// @vitest-environment jsdom
import { cleanup, render, screen } from '@testing-library/react'
import { MemoryRouter, Route, Routes } from 'react-router-dom'
import { afterEach, expect, it, vi } from 'vitest'
import MiniShell from '@/tg-mini/layout/MiniShell'

const ctx = vi.hoisted(() => ({ hidden: ['cidr'] as string[] }))
vi.mock('@/tg-mini/context/TgAuthContext', () => ({
  useTgAuth: () => ({
    status: 'authenticated',
    settings: { username: 'admin', hidden_sections: ctx.hidden },
    features: {},
    isAdmin: true,
  }),
}))
vi.mock('@/tg-mini/api', () => ({ getTgMiniPublicConfig: vi.fn() }))
vi.mock('@/tg-mini/components/MiniBottomNav', () => ({ default: () => null }))
afterEach(cleanup)

const open = (path: string) =>
  render(
    <MemoryRouter initialEntries={[path]}>
      <Routes>
        <Route element={<MiniShell />}>
          <Route index element={<p>Сводка</p>} />
          <Route path="cidr" element={<p>Экран CIDR</p>} />
        </Route>
      </Routes>
    </MemoryRouter>,
  )

it('скрытый раздел не открывается и по прямой ссылке', () => {
  open('/cidr')
  expect(screen.queryByText('Экран CIDR')).toBeNull()
  expect(screen.getByText('Сводка')).toBeTruthy()
  cleanup()
  ctx.hidden = []
  open('/cidr')
  expect(screen.getByText('Экран CIDR')).toBeTruthy()
})
