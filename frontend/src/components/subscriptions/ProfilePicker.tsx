import { useMemo, useState } from 'react'
import { ChevronDown, Search } from 'lucide-react'
import type { SubscriptionCandidate, SubscriptionItem } from '@/api/subscriptions'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { cn } from '@/lib/utils'

const keyOf = (item: SubscriptionItem) => `${item.config_id}|${item.kind}`

/** Имя узла с выбором всех его профилей в одно нажатие. */
function NodeToggle({
  node,
  items,
  selected,
  onToggle,
}: {
  node: string
  items: SubscriptionItem[]
  selected: Set<string>
  onToggle: (items: SubscriptionItem[], on: boolean) => void
}) {
  const any = items.some((item) => selected.has(keyOf(item)))
  return (
    <div className="flex items-center justify-between gap-2 text-xs">
      <p className="font-medium text-muted-foreground">{node}</p>
      {items.length > 0 && (
        <button type="button" className="text-primary hover:underline" aria-label={`${any ? 'Снять' : 'Выбрать'} узел ${node}`} onClick={() => onToggle(items, !any)}>
          {any ? 'Снять узел' : 'Весь узел'}
        </button>
      )}
    </div>
  )
}

type Props = {
  candidates: SubscriptionCandidate[]
  value: SubscriptionItem[]
  onChange: (items: SubscriptionItem[]) => void
  /** Профиль уже даёт автоподбор: виден как выбранный, снимается только в самом правиле. */
  isAuto?: (client: string, kind: string) => boolean
}

const AUTO_HINT = 'Добавлено автоподбором. Меняется в блоке «Добавлять новые узлы автоматически»'

/** Клиент → узлы → виды профилей. Клиенты свёрнуты, раскрыты только уже выбранные. */
export default function ProfilePicker({ candidates, value, onChange, isAuto = () => false }: Props) {
  const [query, setQuery] = useState('')
  const [toggled, setToggled] = useState<Record<string, boolean>>({})
  // При открытии: раскрыто то, что уже выбрано; дальше решает пользователь
  const [initial] = useState(
    () =>
      new Set([
        ...value.map((item) => item.config_id),
        ...candidates.filter((row) => row.kinds.some(({ kind }) => isAuto(row.client_name, kind))).map((row) => row.config_id),
      ]),
  )
  const selected = useMemo(() => new Set(value.map(keyOf)), [value])

  const clients = useMemo(() => {
    const groups = new Map<string, Map<string, SubscriptionCandidate[]>>()
    const needle = query.trim().toLowerCase()
    for (const row of candidates) {
      if (needle && !`${row.client_name} ${row.node}`.toLowerCase().includes(needle)) continue
      const nodes = groups.get(row.client_name) ?? new Map<string, SubscriptionCandidate[]>()
      nodes.set(row.node, [...(nodes.get(row.node) ?? []), row])
      groups.set(row.client_name, nodes)
    }
    return [...groups].sort(([a], [b]) => a.localeCompare(b))
  }, [candidates, query])

  const setMany = (items: SubscriptionItem[], on: boolean) => {
    const keys = new Set(items.map(keyOf))
    onChange(on ? [...value, ...items.filter((item) => !selected.has(keyOf(item)))] : value.filter((item) => !keys.has(keyOf(item))))
  }

  return (
    <div className="space-y-2">
      <div className="relative">
        <Search size={14} className="absolute left-3 top-1/2 -translate-y-1/2 text-muted-foreground" aria-hidden />
        <Input
          value={query}
          onChange={(event) => setQuery(event.target.value)}
          placeholder="Клиент или узел"
          aria-label="Поиск клиента или узла"
          className="pl-8"
        />
      </div>
      {clients.length === 0 && <p className="py-4 text-center text-sm text-muted-foreground">Ничего не найдено</p>}
      {clients.map(([client, nodes]) => {
        const rows = [...nodes.values()].flat()
        const every = rows.flatMap((row) => row.kinds.map(({ kind }) => ({ config_id: row.config_id, kind })))
        const all = every.filter((item) => !isAuto(client, item.kind))
        const picked = all.filter((item) => selected.has(keyOf(item))).length
        const count = picked + every.length - all.length
        const open = toggled[client] ?? (query.trim() !== '' || rows.some((row) => initial.has(row.config_id)))
        return (
          <div key={client} className="rounded-lg border">
            <button
              type="button"
              aria-expanded={open}
              onClick={() => setToggled((prev) => ({ ...prev, [client]: !open }))}
              className="flex w-full items-center gap-2 px-3 py-2.5 text-left text-sm"
            >
              <ChevronDown size={14} className={cn('shrink-0 transition-transform', !open && '-rotate-90')} aria-hidden />
              <span className="min-w-0 flex-1 truncate font-medium">{client}</span>
              <span className="text-xs text-muted-foreground">
                {count ? `выбрано ${count} из ${every.length}` : `узлов: ${nodes.size}`}
              </span>
            </button>
            {open && (
              <div className="space-y-3 border-t px-3 py-3">
                {nodes.size > 1 && (
                  <div className="space-y-1.5">
                    <p className="text-xs font-medium text-muted-foreground">Сразу на всех узлах</p>
                    <div className="flex flex-wrap gap-1.5">
                      {[...new Map(rows.flatMap((row) => row.kinds.map((k) => [k.kind, k.label])))].map(([kind, label]) => {
                        const same = all.filter((item) => item.kind === kind)
                        const auto = isAuto(client, kind)
                        const on = auto || same.every((item) => selected.has(keyOf(item)))
                        return (
                          <button
                            key={kind}
                            type="button"
                            aria-pressed={on}
                            aria-label={`${label} на всех узлах`}
                            disabled={auto}
                            title={auto ? AUTO_HINT : undefined}
                            onClick={() => setMany(same, !on)}
                            className={cn(
                              'rounded-md border border-dashed px-2.5 py-1.5 text-xs transition-colors',
                              on ? 'border-primary bg-primary/10 text-primary' : 'text-muted-foreground hover:bg-muted',
                            )}
                          >
                            {label}
                            {auto && ' · авто'}
                          </button>
                        )
                      })}
                    </div>
                  </div>
                )}
                {[...nodes].map(([node, configs]) => (
                  <div key={node} className="space-y-1.5">
                    <NodeToggle
                      node={node}
                      items={all.filter((item) => configs.some((row) => row.config_id === item.config_id))}
                      selected={selected}
                      onToggle={setMany}
                    />
                    <div className="flex flex-wrap gap-1.5">
                      {configs.flatMap((row) =>
                        row.kinds.map(({ kind, label }) => {
                          const item = { config_id: row.config_id, kind }
                          const auto = isAuto(client, kind)
                          const on = auto || selected.has(keyOf(item))
                          return (
                            <button
                              key={keyOf(item)}
                              type="button"
                              aria-pressed={on}
                              disabled={auto}
                              title={auto ? AUTO_HINT : undefined}
                              onClick={() => setMany([item], !on)}
                              className={cn(
                                'rounded-md border px-2.5 py-1.5 text-xs transition-colors',
                                on ? 'border-primary bg-primary/10 text-primary' : 'text-muted-foreground hover:bg-muted',
                              )}
                            >
                              {label}
                              {auto && ' · авто'}
                            </button>
                          )
                        }),
                      )}
                    </div>
                  </div>
                ))}
                <div className="flex gap-2">
                  <Button type="button" variant="ghost" size="sm" className="h-7 px-2 text-xs" onClick={() => setMany(all, true)}>
                    Выбрать все
                  </Button>
                  {picked > 0 && (
                    <Button type="button" variant="ghost" size="sm" className="h-7 px-2 text-xs" onClick={() => setMany(all, false)}>
                      Снять
                    </Button>
                  )}
                </div>
              </div>
            )}
          </div>
        )
      })}
    </div>
  )
}
