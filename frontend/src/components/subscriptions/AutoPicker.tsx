import { useMemo } from 'react'
import type { SubscriptionAuto, SubscriptionCandidate } from '@/api/subscriptions'
import { Label } from '@/components/ui/label'
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@/components/ui/select'
import { cn } from '@/lib/utils'

type Props = {
  candidates: SubscriptionCandidate[]
  value: SubscriptionAuto
  onChange: (auto: SubscriptionAuto) => void
}

/** Правило автоподбора: клиент и виды профилей. Узлы не выбираются: подходят все, и будущие тоже. */
export default function AutoPicker({ candidates, value, onChange }: Props) {
  const clients = useMemo(
    () => [...new Set([...candidates.map((row) => row.client_name), value.client_name])].filter(Boolean).sort((a, b) => a.localeCompare(b)),
    [candidates, value.client_name],
  )
  // Виды со всех узлов, а не только этого клиента: на новом сервере у него может появиться другой протокол
  const kinds = useMemo(() => [...new Map(candidates.flatMap((row) => row.kinds.map((k) => [k.kind, k.label])))], [candidates])
  const nodes = new Set(
    candidates
      .filter((row) => row.client_name === value.client_name && row.kinds.some(({ kind }) => value.kinds.includes(kind)))
      .map((row) => row.node),
  )

  return (
    <div className="space-y-3 rounded-lg border px-3 py-3">
      <div className="space-y-1.5">
        <Label htmlFor="subscription-auto-client">Клиент</Label>
        <Select value={value.client_name} onValueChange={(client_name) => onChange({ ...value, client_name })}>
          <SelectTrigger id="subscription-auto-client">
            <SelectValue placeholder="Выберите клиента" />
          </SelectTrigger>
          <SelectContent>
            {clients.map((client) => (
              <SelectItem key={client} value={client}>
                {client}
              </SelectItem>
            ))}
          </SelectContent>
        </Select>
      </div>
      <div className="flex flex-wrap gap-1.5" role="group" aria-label="Виды профилей">
        {kinds.map(([kind, label]) => {
          const on = value.kinds.includes(kind)
          return (
            <button
              key={kind}
              type="button"
              aria-pressed={on}
              onClick={() => onChange({ ...value, kinds: on ? value.kinds.filter((k) => k !== kind) : [...value.kinds, kind] })}
              className={cn(
                'rounded-md border px-2.5 py-1.5 text-xs transition-colors',
                on ? 'border-primary bg-primary/10 text-primary' : 'text-muted-foreground hover:bg-muted',
              )}
            >
              {label}
            </button>
          )
        })}
      </div>
      <p className="text-xs text-muted-foreground">
        {nodes.size > 0 && `Сейчас подходят узлы: ${[...nodes].join(', ')}. `}
        На новом сервере создайте клиента с тем же именем, и профиль придёт в приложение сам.
      </p>
    </div>
  )
}
