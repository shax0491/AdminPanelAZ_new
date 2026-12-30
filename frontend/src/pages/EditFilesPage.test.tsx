// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

const api = vi.hoisted(() => ({
  getEditFiles: vi.fn(),
  getEditFileContent: vi.fn(),
  saveEditFile: vi.fn(async () => ({ message: 'ok' })),
  saveEditFilesBatch: vi.fn(async () => ({ message: 'ok' })),
}))

const node = vi.hoisted(() => ({
  active: { id: 1, name: 'node-a', status: 'online' },
  nodes: [] as unknown[],
}))

const notif = vi.hoisted(() => ({ success: vi.fn(), error: vi.fn() }))

vi.mock('@/api/client', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/api/client')>()),
  ...api,
}))
vi.mock('@/context/AuthContext', () => ({
  useAuth: () => ({ user: { id: 1, role: 'admin' } }),
}))
vi.mock('@/context/NodeContext', () => ({
  useNode: () => ({
    activeNode: node.active,
    activeNodeHa: null,
    nodes: node.nodes,
    loading: false,
  }),
}))
vi.mock('@/context/NotificationContext', () => ({ useNotifications: () => notif }))
const progress = vi.hoisted(() => ({
  startGlobal: vi.fn(),
  doneGlobal: vi.fn(),
  withInline: <T,>(fn: () => Promise<T>) => fn(),
  trackBackgroundTask: vi.fn(),
}))
vi.mock('@/context/ProgressContext', () => ({ useProgress: () => progress }))
vi.mock('@/hooks/useHaReplicaReadonly', () => ({ useHaReplicaReadonly: () => false }))

const ipv6 = vi.hoisted(() => ({ summary: null as { enabled: boolean } | null }))
vi.mock('@/hooks/useNodeIpv6', () => ({ useNodeIpv6Summary: () => ipv6.summary }))

import EditFilesPage from '@/pages/EditFilesPage'

const FILES = [{ key: 'include_ips', title: 'Включить IP/CIDR', filename: 'include-ips.txt' }]

beforeEach(() => {
  node.active = { id: 1, name: 'node-a', status: 'online' }
  for (const fn of Object.values(api)) fn.mockClear()
  notif.success.mockClear()
  notif.error.mockClear()
  api.getEditFiles.mockResolvedValue(FILES)
  api.getEditFileContent.mockResolvedValue({ key: 'include_ips', content: '10.0.0.0/8\n' })
})

afterEach(() => {
  cleanup()
})

function renderPage(url = '/edit-files') {
  return render(
    <MemoryRouter initialEntries={[url]}>
      <EditFilesPage />
    </MemoryRouter>,
  )
}

function editor(container: HTMLElement): HTMLTextAreaElement {
  const el = container.querySelector('textarea')
  if (!el) throw new Error('editor not found')
  return el
}

describe('EditFilesPage файлы IPv6', () => {
  it.each([
    [false, 0],
    [true, 1],
  ])('Dual-Stack узла %s', async (enabled, count) => {
    ipv6.summary = { enabled }
    api.getEditFiles.mockResolvedValue([
      ...FILES,
      { key: 'ipv6_profile', title: 'IPv6 — профили клиентов', filename: 'ipv6-profile.txt' },
    ])
    const { container } = renderPage()
    await waitFor(() => expect(editor(container).value).toBe('10.0.0.0/8\n'))
    expect(screen.queryAllByText('IPv6 — профили клиентов').length).toBe(count)
  })
})

describe('EditFilesPage неиспользуемые файлы DNS', () => {
  it('скрывает deny3-rpz, warp-rpz и custom3.lua, остальные показывает', async () => {
    api.getEditFiles.mockResolvedValue([
      ...FILES,
      { key: 'deny2_rpz', title: 'Файл deny2', filename: 'deny2-rpz.txt' },
      { key: 'deny3_rpz', title: 'Файл deny3', filename: 'deny3-rpz.txt' },
      { key: 'warp_rpz', title: 'Файл warp', filename: 'warp-rpz.txt' },
      { key: 'kresd_custom2', title: 'Файл custom2', filename: 'custom2.lua' },
      { key: 'kresd_custom3', title: 'Файл custom3', filename: 'custom3.lua' },
    ])
    const { container } = renderPage()
    await waitFor(() => expect(editor(container).value).toBe('10.0.0.0/8\n'))
    for (const title of ['Файл deny3', 'Файл warp', 'Файл custom3']) expect(screen.queryAllByText(title)).toHaveLength(0)
    for (const title of ['Файл deny2', 'Файл custom2']) expect(screen.queryAllByText(title).length).toBeGreaterThan(0)
  })
})

describe('EditFilesPage черновик при смене узла', () => {
  it('не стирает несохранённые правки при переключении узла', async () => {
    const { container, rerender } = renderPage()
    await waitFor(() => expect(editor(container).value).toBe('10.0.0.0/8\n'))

    fireEvent.change(editor(container), { target: { value: '10.0.0.0/8\n192.168.0.0/16\n' } })
    expect(screen.getByText('изменено')).toBeTruthy()

    node.active = { id: 2, name: 'node-b', status: 'online' }
    rerender(
      <MemoryRouter initialEntries={['/edit-files']}>
        <EditFilesPage />
      </MemoryRouter>,
    )

    await waitFor(() => expect(screen.getByText(/Правки относятся к файлу другого узла/)).toBeTruthy())
    expect(editor(container).value).toBe('10.0.0.0/8\n192.168.0.0/16\n')
    expect(api.getEditFileContent).toHaveBeenCalledTimes(1)
  })

  it('сохраняет черновик при возврате на исходный узел', async () => {
    const { container, rerender } = renderPage()
    await waitFor(() => expect(editor(container).value).toBe('10.0.0.0/8\n'))
    fireEvent.change(editor(container), { target: { value: 'edited\n' } })

    node.active = { id: 2, name: 'node-b', status: 'online' }
    api.getEditFileContent.mockResolvedValue({ key: 'include_ips', content: 'node-b\n' })
    rerender(
      <MemoryRouter initialEntries={['/edit-files']}>
        <EditFilesPage />
      </MemoryRouter>,
    )
    await waitFor(() => expect(screen.getByText(/Правки относятся к файлу другого узла/)).toBeTruthy())

    node.active = { id: 1, name: 'node-a', status: 'online' }
    rerender(
      <MemoryRouter initialEntries={['/edit-files']}>
        <EditFilesPage />
      </MemoryRouter>,
    )
    await waitFor(() => expect(screen.queryByText(/Правки относятся к файлу другого узла/)).toBeNull())

    expect(api.getEditFileContent).toHaveBeenCalledTimes(1)
    expect(editor(container).value).toBe('edited\n')
    expect(screen.getByText('изменено')).toBeTruthy()
  })

  it('ответ сохранения файла A не применяется к открытому файлу B', async () => {
    api.getEditFiles.mockResolvedValue([
      { key: 'include_ips', title: 'Список A', filename: 'include-ips.txt' },
      { key: 'include_hosts', title: 'Список B', filename: 'include-hosts.txt' },
    ])
    api.getEditFileContent.mockImplementation(async (key: string) => ({
      key,
      content: key === 'include_ips' ? 'a\n' : 'b\n',
    }))
    let resolveSave!: (value: { message: string }) => void
    api.saveEditFilesBatch.mockReturnValue(
      new Promise((resolve) => {
        resolveSave = resolve
      }),
    )

    const { container } = renderPage()
    await waitFor(() => expect(editor(container).value).toBe('a\n'))
    fireEvent.change(editor(container), { target: { value: 'a edited\n' } })
    fireEvent.click(screen.getByRole('button', { name: 'Сохранить' }))
    await waitFor(() => expect(api.saveEditFilesBatch).toHaveBeenCalledTimes(1))

    fireEvent.click(screen.getByText('Список B'))
    await waitFor(() => expect(screen.getByRole('button', { name: 'Переключить' })).toBeTruthy())
    fireEvent.click(screen.getByRole('button', { name: 'Переключить' }))
    await waitFor(() => expect(editor(container).value).toBe('b\n'))
    expect(screen.queryByText('изменено')).toBeNull()

    resolveSave({ message: 'ok' })
    await waitFor(() => expect(notif.success).toHaveBeenCalled())

    expect(editor(container).value).toBe('b\n')
    expect(screen.queryByText('изменено')).toBeNull()
    expect((screen.getByRole('button', { name: 'Отменить правки' }) as HTMLButtonElement).disabled).toBe(
      true,
    )
  })

  it('ответ «Сохранить и применить» не применяется к другому открытому файлу', async () => {
    api.getEditFiles.mockResolvedValue([
      { key: 'include_ips', title: 'Список A', filename: 'include-ips.txt' },
      { key: 'include_hosts', title: 'Список B', filename: 'include-hosts.txt' },
    ])
    api.getEditFileContent.mockImplementation(async (key: string) => ({
      key,
      content: key === 'include_ips' ? 'a\n' : 'b\n',
    }))
    let resolveApply!: (value: { message: string }) => void
    api.saveEditFile.mockReturnValue(
      new Promise((resolve) => {
        resolveApply = resolve
      }),
    )

    const { container } = renderPage()
    await waitFor(() => expect(editor(container).value).toBe('a\n'))
    fireEvent.change(editor(container), { target: { value: 'a edited\n' } })
    fireEvent.click(screen.getByRole('button', { name: 'Сохранить и применить' }))
    await waitFor(() => expect(screen.getByText('Применить изменения к VPN?')).toBeTruthy())
    const applyButtons = screen.getAllByRole('button', { name: 'Сохранить и применить' })
    fireEvent.click(applyButtons[applyButtons.length - 1])
    await waitFor(() => expect(api.saveEditFile).toHaveBeenCalledTimes(1))

    fireEvent.click(screen.getByText('Список B'))
    await waitFor(() => expect(screen.getByRole('button', { name: 'Переключить' })).toBeTruthy())
    fireEvent.click(screen.getByRole('button', { name: 'Переключить' }))
    await waitFor(() => expect(editor(container).value).toBe('b\n'))

    resolveApply({ message: 'ok' })
    await waitFor(() => expect(notif.success).toHaveBeenCalled())

    expect(editor(container).value).toBe('b\n')
    expect(screen.queryByText('изменено')).toBeNull()
  })

  it('позволяет явно загрузить файл нового узла', async () => {
    const { container, rerender } = renderPage()
    await waitFor(() => expect(editor(container).value).toBe('10.0.0.0/8\n'))
    fireEvent.change(editor(container), { target: { value: 'edited\n' } })

    node.active = { id: 2, name: 'node-b', status: 'online' }
    api.getEditFileContent.mockResolvedValue({ key: 'include_ips', content: 'node-b\n' })
    rerender(
      <MemoryRouter initialEntries={['/edit-files']}>
        <EditFilesPage />
      </MemoryRouter>,
    )
    await waitFor(() => expect(screen.getByText(/Правки относятся к файлу другого узла/)).toBeTruthy())

    fireEvent.click(screen.getByRole('button', { name: 'Загрузить с текущего узла' }))

    await waitFor(() => expect(editor(container).value).toBe('node-b\n'))
  })

  it('не разрешает сравнение с сервером для черновика другого узла', async () => {
    const { container, rerender } = renderPage()
    await waitFor(() => expect(editor(container).value).toBe('10.0.0.0/8\n'))
    fireEvent.change(editor(container), { target: { value: 'edited\n' } })

    node.active = { id: 2, name: 'node-b', status: 'online' }
    api.getEditFileContent.mockResolvedValue({ key: 'include_ips', content: 'node-b\n' })
    rerender(
      <MemoryRouter initialEntries={['/edit-files']}>
        <EditFilesPage />
      </MemoryRouter>,
    )
    await waitFor(() => expect(screen.getByText(/Правки относятся к файлу другого узла/)).toBeTruthy())

    const compare = screen.getByRole('button', { name: 'Сравнить с сервером' }) as HTMLButtonElement
    expect(compare.disabled).toBe(true)
    fireEvent.click(compare)
    expect(api.getEditFileContent).toHaveBeenCalledTimes(1)
    expect(editor(container).value).toBe('edited\n')
  })

  it('«Обновить» не возвращает файл из ?file= поверх ручного выбора', async () => {
    api.getEditFiles.mockResolvedValue([
      { key: 'include_ips', title: 'Список A', filename: 'include-ips.txt' },
      { key: 'include_hosts', title: 'Список B', filename: 'include-hosts.txt' },
    ])
    api.getEditFileContent.mockImplementation(async (key: string) => ({
      key,
      content: key === 'include_ips' ? 'a\n' : 'b\n',
    }))

    const { container } = renderPage('/edit-files?file=include_hosts')
    await waitFor(() => expect(editor(container).value).toBe('b\n'))
    fireEvent.click(screen.getByText('Список A'))
    await waitFor(() => expect(editor(container).value).toBe('a\n'))

    fireEvent.click(screen.getByRole('button', { name: 'Обновить' }))
    await waitFor(() => expect(notif.success).toHaveBeenCalled())

    expect(editor(container).value).toBe('a\n')
  })

  async function openStaleDraft() {
    const view = renderPage()
    await waitFor(() => expect(editor(view.container).value).toBe('10.0.0.0/8\n'))
    fireEvent.change(editor(view.container), { target: { value: 'edited\n' } })
    node.active = { id: 2, name: 'node-b', status: 'online' }
    api.getEditFileContent.mockResolvedValue({ key: 'include_ips', content: 'node-b\n' })
    view.rerender(
      <MemoryRouter initialEntries={['/edit-files']}>
        <EditFilesPage />
      </MemoryRouter>,
    )
    await waitFor(() => expect(screen.getByText(/Правки относятся к файлу другого узла/)).toBeTruthy())
    return view
  }

  it('«Обновить» из устаревшего черновика снимает блокировку сохранения', async () => {
    const { container } = await openStaleDraft()

    fireEvent.click(screen.getByRole('button', { name: 'Обновить' }))
    const confirmButtons = await screen.findAllByRole('button', { name: 'Обновить' })
    fireEvent.click(confirmButtons[confirmButtons.length - 1])

    await waitFor(() => expect(editor(container).value).toBe('node-b\n'))
    expect(screen.queryByText(/Правки относятся к файлу другого узла/)).toBeNull()
  })

  it('«Отменить» на устаревшем черновике загружает файл текущего узла', async () => {
    const { container } = await openStaleDraft()

    fireEvent.click(screen.getByRole('button', { name: 'Отменить правки' }))

    await waitFor(() => expect(editor(container).value).toBe('node-b\n'))
    expect(screen.queryByText(/Правки относятся к файлу другого узла/)).toBeNull()
  })

  it('редактор только для чтения, когда узел недоступен для записи', async () => {
    node.active = { id: 1, name: 'node-a', status: 'offline' }
    const { container } = renderPage()
    await waitFor(() => expect(editor(container).value).toBe('10.0.0.0/8\n'))
    expect(editor(container).readOnly).toBe(true)
  })
})
