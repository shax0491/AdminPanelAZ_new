
interface Props {
  id: string
  hosts: string[]
  value: string
  onChange: (v: string) => void
  disabled?: boolean
  className?: string
}

// Выбор адреса входа из списка remote узла (Настройки AntiZapret → OpenVPN). Пусто = стандартно: AWG — первый адрес, OpenVPN — весь список.
export default function EntryHostSelect({ id, hosts, value, onChange, disabled, className }: Props) {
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
