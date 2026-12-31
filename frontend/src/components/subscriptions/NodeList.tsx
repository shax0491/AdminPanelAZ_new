import { ArrowDown, ArrowUp, Plus, X } from 'lucide-react'
import { Button } from '@/components/ui/button'

export type NodeOption = { id: number; name: string }

type Props = {
  /** Узлы подписки в нужном порядке. */
  nodes: NodeOption[]
  onOrder: (ids: number[]) => void
  /** Только при автоподборе: в ручном режиме узел убирают снятием его профилей. */
  excluded?: NodeOption[]
  onExclude?: (id: number, on: boolean) => void
}

/** Порядок узлов в приложении и узлы, которые автоподбор пропускает. */
export default function NodeList({ nodes, onOrder, excluded = [], onExclude }: Props) {
  const move = (index: number, delta: number) => {
    const ids = nodes.map((node) => node.id)
    ids.splice(index + delta, 0, ...ids.splice(index, 1))
    onOrder(ids)
  }

  return (
    <div className="space-y-2">
      <ol className="space-y-1.5">
        {nodes.map((node, index) => (
          <li key={node.id} className="flex items-center gap-1 rounded-lg border py-1 pl-3 pr-1 text-sm">
            <span className="w-5 shrink-0 text-xs text-muted-foreground">{index + 1}</span>
            <span className="min-w-0 flex-1 truncate">{node.name}</span>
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
          </li>
        ))}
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
