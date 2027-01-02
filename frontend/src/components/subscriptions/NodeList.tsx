import { ArrowDown, ArrowUp, Plus, X } from 'lucide-react'
import type { AddressMode, NodeAddresses, SubscriptionNode } from '@/api/subscriptions'
import { ADDRESS_MODES, entriesSummary } from '@/components/subscriptions/addressOrder'
import { Button } from '@/components/ui/button'
import { cn } from '@/lib/utils'

export type NodeOption = { id: number; name: string }

type Props = {
  /** Узлы подписки в нужном порядке. */
  nodes: NodeOption[]
  onOrder: (ids: number[]) => void
  /** Только при автоподборе: в ручном режиме узел убирают снятием его профилей. */
  excluded?: NodeOption[]
  onExclude?: (id: number, on: boolean) => void
  /** Входы узлов; null - ещё загружаются. */
  entries: SubscriptionNode[] | null
  mode: AddressMode
  own: Record<string, NodeAddresses>
  onOwn: (id: number, value: NodeAddresses) => void
}

const AS_ALL: NodeAddresses = { mode: '', without: [] }

/** Порядок узлов в приложении, их входы (прямой адрес, RU-прокси) и узлы, которые автоподбор пропускает. */
export default function NodeList({ nodes, onOrder, excluded = [], onExclude, entries, mode, own, onOwn }: Props) {
  const move = (index: number, delta: number) => {
    const ids = nodes.map((node) => node.id)
    ids.splice(index + delta, 0, ...ids.splice(index, 1))
    onOrder(ids)
  }

  return (
    <div className="space-y-2">
      <ol className="space-y-1.5">
        {nodes.map((node, index) => {
          const entry = entries?.find(({ id }) => id === node.id)
          const choice = own[node.id] ?? AS_ALL
          const summary = entriesSummary(entry, mode, choice)
          return (
            <li key={node.id} className="space-y-1.5 rounded-lg border py-1 pl-3 pr-1 text-sm">
              <div className="flex items-center gap-1">
              <span className="w-5 shrink-0 text-xs text-muted-foreground">{index + 1}</span>
              <span className="min-w-0 flex-1">
                  {node.name}
                  {entries && (
                    <span className={cn('text-xs', summary ? 'text-muted-foreground' : 'text-destructive')}>
                      {' · '}
                      {summary || 'нет RU-прокси: узел не придёт в приложение'}
                    </span>
                  )}
                </span>
              <Button type="button" variant="ghost" size="icon" className="h-8 w-8" disabled={index === 0} aria-label={`${node.name}: выше`} onClick={() => move(index, -1)}>
                <ArrowUp size={14} aria-hidden />
              </Button>
              <Button type="button" variant="ghost" size="icon" className="h-8 w-8" disabled={index === nodes.length - 1} aria-label={`${node.name}: ниже`} onClick={() => move(index, 1)}>
                <ArrowDown size={14} aria-hidden />
              </Button>
              {onExclude && (
                <Button type="button" variant="ghost" size="icon" className="h-8 w-8 text-destructive" title="Исключить узел" aria-label={`Исключить узел ${node.name}`} onClick={() => onExclude(node.id, true)}>
                  <X size={14} aria-hidden />
                </Button>
              )}
              </div>
              <div className="flex flex-wrap items-center gap-1.5 pb-1 pr-2">
                <select
                  value={choice.mode}
                  aria-label={`Входы узла ${node.name}`}
                  onChange={(event) => onOwn(node.id, { ...choice, mode: event.target.value as NodeAddresses['mode'] })}
                  className="h-8 rounded-md border border-input bg-background px-2 text-xs"
                >
                  <option value="">Как во всей подписке</option>
                  {ADDRESS_MODES.map(({ value, label }) => (
                    <option key={value} value={value}>
                      {label}
                    </option>
                  ))}
                </select>
                {(choice.mode || mode) !== 'direct' &&
                  entry?.relays.map(({ key, name, status, addresses }) => {
                    const on = !choice.without.includes(key)
                    return (
                      <button
                        key={key}
                        type="button"
                        aria-pressed={on}
                        aria-label={`RU-прокси ${name} для ${node.name}`}
                        title={addresses.join('\n')}
                        onClick={() =>
                          onOwn(node.id, {
                            ...choice,
                            without: on ? [...choice.without, key] : choice.without.filter((other) => other !== key),
                          })
                        }
                        className={cn(
                          'rounded-md border px-2.5 py-1.5 text-xs transition-colors',
                          on ? 'border-primary bg-primary/10 text-primary' : 'text-muted-foreground line-through hover:bg-muted',
                        )}
                      >
                        {name}
                        {status === 'offline' && ' · не в сети'}
                      </button>
                    )
                  })}
              </div>
            </li>
          )
        })}
      </ol>
      {onExclude && excluded.length > 0 && (
        <div className="space-y-1.5">
          <p className="text-xs font-medium">Исключённые узлы</p>
          <div className="flex flex-wrap gap-1.5">
            {excluded.map((node) => (
              <button
                key={node.id}
                type="button"
                aria-label={`Вернуть узел ${node.name}`}
                title="Вернуть в подписку"
                onClick={() => onExclude(node.id, false)}
                className="inline-flex items-center gap-1 rounded-md border border-dashed px-2.5 py-1.5 text-xs text-muted-foreground hover:bg-muted"
              >
                <span className="line-through">{node.name}</span>
                <Plus size={12} aria-hidden />
              </button>
            ))}
          </div>
        </div>
      )}
    </div>
  )
}
