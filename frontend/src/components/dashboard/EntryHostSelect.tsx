import { useEffect, useState } from 'react'
import { getEntryHosts } from '@/api/configs'

interface Props {
  id: string
  value: string
  onChange: (v: string) => void
  disabled?: boolean
  className?: string
}

// Выбор адреса входа из списка remote узла (Настройки AntiZapret → OpenVPN). Пусто = стандартно: AWG — первый адрес, OpenVPN — весь список.
export default function EntryHostSelect({ id, value, onChange, disabled, className }: Props) {
  const [hosts, setHosts] = useState<string[]>([])
  useEffect(() => {
    getEntryHosts().then(setHosts).catch(() => setHosts([]))
  }, [])
  // сохранённый адрес, которого уже нет в списке, не показываем как выбранный: клиент получает стандартный
  const current = hosts.includes(value) ? value : ''
  return (
    <select
      id={id}
      value={current}
      onChange={(e) => onChange(e.target.value)}
      disabled={disabled}
      className={className ?? 'h-10 w-full rounded-md border border-input bg-background px-3 text-sm'}
    >
      <option value="">Узел по умолчанию (первый адрес списка)</option>
      {hosts.map((h) => (
        <option key={h} value={h}>
          {h}
        </option>
      ))}
    </select>
  )
}
