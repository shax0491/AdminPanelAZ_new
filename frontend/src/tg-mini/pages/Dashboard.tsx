import { useCallback, useEffect, useRef, useState, type ReactNode } from 'react'
import { Link } from 'react-router-dom'
import {
  Copy,
  FileKey,
  Radio,
  Search,
  Server,
  Shield,
  Wifi,
  WifiOff,
} from 'lucide-react'
import type { LucideIcon } from 'lucide-react'
import { ApiError } from '@/api/client'
import { formatBytes } from '@/lib/trafficFormat'
import MetricCard from '@/components/noc/MetricCard'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Card, CardContent, CardHeader, CardTitle } from '@/components/ui/card'
import MiniListToolbar, { matchesSearchQuery, type ProtocolFilter } from '@/tg-mini/components/MiniListToolbar'
import MiniPageHeader from '@/tg-mini/components/MiniPageHeader'
import { formatDateTime } from '@/lib/datetime'
import { PROTOCOL_ORDER, protocolLabel, type Protocol } from '@/lib/vpnTypes'
import { cn } from '@/lib/utils'
import { getTgDashboard } from '@/tg-mini/api'
import { useTgAuth } from '@/tg-mini/context/TgAuthContext'
import { isVpnTypeEnabled } from '@/tg-mini/lib/vpnVisibility'
import type { TgMiniDashboard } from '@/types'

function DashboardSkeleton() {
  return (
    <div className="tg-mini-dashboard space-y-4" aria-busy="true" aria-label="Загрузка дашборда">
      <div className="tg-mini-skeleton tg-mini-skeleton-summary" />
      <div className="tg-mini-cards">
        {Array.from({ length: 4 }).map((_, index) => (
          <div key={index} className="tg-mini-skeleton tg-mini-skeleton-card" />
        ))}
      </div>
      <div className="tg-mini-skeleton tg-mini-skeleton-section" />
      <div className="tg-mini-skeleton tg-mini-skeleton-section" />
    </div>
  )
}

function SecondaryMetric({
  label,
  value,
  icon: Icon,
  sub,
  to,
}: {
  label: string
  value: ReactNode
  icon: LucideIcon
  sub?: string
  to?: string
}) {
  const content = (
    <Card className={cn('tg-mini-card', to && 'tg-mini-metric-link')}>
      <CardContent className="p-3.5">
        <div className="flex items-start justify-between gap-2">
          <span className="text-xs font-medium uppercase tracking-wide text-muted-foreground">{label}</span>
          <div className="rounded-md bg-muted p-1.5 text-muted-foreground">
            <Icon size={15} aria-hidden />
          </div>
        </div>
        <div className="mono mt-2 text-xl font-bold tracking-tight tabular-nums">{value}</div>
        {sub && <p className="mt-1 text-xs text-muted-foreground">{sub}</p>}
      </CardContent>
    </Card>
  )

  if (to) {
    return (
      <Link to={to} className="block min-w-0">
        {content}
      </Link>
    )
  }

  return content
}

function CopyableServerIp({ ip }: { ip: string | null }) {
  const [hint, setHint] = useState<string | null>(null)

  const copy = async () => {
    if (!ip) return
    try {
      await navigator.clipboard.writeText(ip)
      window.Telegram?.WebApp.HapticFeedback?.notificationOccurred('success')
      setHint('Скопировано')
      window.setTimeout(() => setHint(null), 1800)
    } catch {
      setHint('Не удалось скопировать')
      window.setTimeout(() => setHint(null), 1800)
    }
  }

  if (!ip) {
    return <span className="text-muted-foreground">—</span>
  }

  return (
    <button type="button" className="tg-mini-copy-ip" onClick={() => void copy()} title="Скопировать IP">
      <span className="mono truncate">{ip}</span>
      <Copy size={14} className="shrink-0 opacity-60" aria-hidden />
      {hint && <span className="tg-mini-copy-hint">{hint}</span>}
    </button>
  )
}

function FilterEmptyState({ onReset }: { onReset: () => void }) {
  return (
    <div className="tg-mini-filter-empty">
      <Search size={20} className="text-muted-foreground" aria-hidden />
      <p className="text-sm font-medium">Ничего не найдено</p>
      <p className="text-xs text-muted-foreground">Измените поиск или сбросьте фильтр</p>
      <Button type="button" variant="outline" size="sm" className="mt-1" onClick={onReset}>
        Сбросить
      </Button>
    </div>
  )
}

const METRIC_LOOK = {
  openvpn: { icon: Wifi, accent: 'cyan' },
  wireguard: { icon: Radio, accent: 'green' },
  amneziawg2: { icon: Shield, accent: 'amber' },
  amneziawg3: { icon: Shield, accent: 'green' },
} as const

interface Connection {
  key: string
  name: string
  node: string
  rx: number
  tx: number
}

function connectionsOf(data: TgMiniDashboard, protocol: Protocol): Connection[] {
  if (protocol === 'openvpn') {
    return data.openvpn_clients.map((client, index) => ({
      key: `${client.node_id}-${client.common_name}-${index}`,
      name: client.common_name,
      node: client.node_name,
      rx: client.bytes_received,
      tx: client.bytes_sent,
    }))
  }
  return data[`${protocol}_peers`].map((peer) => ({
    key: `${peer.node_id}-${peer.public_key}`,
    name: peer.client_name || `${peer.public_key.slice(0, 8)}…`,
    node: peer.node_name,
    rx: peer.transfer_rx,
    tx: peer.transfer_tx,
  }))
}

export default function Dashboard() {
  const { features } = useTgAuth()
  const [data, setData] = useState<TgMiniDashboard | null>(null)
  const [nodeIds, setNodeIds] = useState<number[]>([])
  const [loading, setLoading] = useState(true)
  const [refreshing, setRefreshing] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [search, setSearch] = useState('')
  const [protocol, setProtocol] = useState<ProtocolFilter>('all')
  const request = useRef(0)

  const load = useCallback(async (options?: { silent?: boolean }) => {
    const current = ++request.current
    if (options?.silent) setRefreshing(true)
    else setLoading(true)
    setError(null)
    try {
      const next = await getTgDashboard(nodeIds)
      // пока узлы опрашивались, выбор могли сменить: ответ на прежний не показываем
      if (current === request.current) setData(next)
    } catch (err) {
      if (current === request.current) setError(err instanceof ApiError ? err.message : 'Ошибка загрузки')
    } finally {
      if (current === request.current) {
        setLoading(false)
        setRefreshing(false)
      }
    }
  }, [nodeIds])

  useEffect(() => {
    void load()
  }, [load])

  if (loading && !data) {
    return <DashboardSkeleton />
  }

  if (!data) {
    return (
      <div className="tg-mini-panel tg-mini-error-state">
        <WifiOff size={28} className="text-destructive" aria-hidden />
        <p className="font-medium">Не удалось загрузить дашборд</p>
        <p className="tg-mini-muted">{error || 'Нет данных'}</p>
        <Button type="button" onClick={() => void load()}>
          Повторить
        </Button>
      </div>
    )
  }

  const enabled = PROTOCOL_ORDER.filter((item) => isVpnTypeEnabled(item, features))
  const connected = (item: Protocol) => data[`connected_${item}`]
  const totalOnline = enabled.reduce((sum, item) => sum + connected(item), 0)
  const shown = enabled
    .filter((item) => protocol === 'all' || protocol === item)
    .map((item) => ({ item, rows: connectionsOf(data, item).filter((row) => matchesSearchQuery(row.name, search)) }))
  const visible = shown.reduce((sum, { rows }) => sum + rows.length, 0)
  const resetFilters = () => {
    setSearch('')
    setProtocol('all')
  }
  const toggleNode = (id: number) =>
    setNodeIds((current) => {
      const next = current.includes(id) ? current.filter((other) => other !== id) : [...current, id]
      return next.length === data.nodes.length ? [] : next
    })
  const silent = data.nodes.filter((node) => node.error && (!nodeIds.length || nodeIds.includes(node.id)))

  return (
    <div className="tg-mini-dashboard space-y-4">
      <MiniPageHeader
        title="Дашборд"
        subtitle={`Обновлено: ${formatDateTime(data.timestamp)}`}
        onRefresh={() => void load({ silent: true })}
        refreshing={refreshing || loading}
      />

      {error && (
        <div className="tg-mini-inline-alert" role="alert">
          {error}
        </div>
      )}

      {data.nodes.length > 1 && (
        <div className="flex flex-wrap gap-1.5" role="group" aria-label="Узлы">
          {[{ id: 0, name: 'Все узлы', online: data.nodes.reduce((sum, node) => sum + node.online, 0) }, ...data.nodes].map((node) => {
            const active = node.id === 0 ? nodeIds.length === 0 : nodeIds.includes(node.id)
            return (
              <button
                key={node.id}
                type="button"
                aria-pressed={active}
                onClick={() => (node.id === 0 ? setNodeIds([]) : toggleNode(node.id))}
                className={cn(
                  'rounded-md border px-2.5 py-1.5 text-xs transition-colors',
                  active ? 'border-primary bg-primary/10 text-primary' : 'text-muted-foreground hover:bg-muted',
                )}
              >
                {node.name} <span className="tabular-nums opacity-70">{node.online}</span>
              </button>
            )
          })}
        </div>
      )}
      {silent.length > 0 && (
        <p className="text-xs text-destructive">Не ответили: {silent.map((node) => node.name).join(', ')}</p>
      )}

      <div className="tg-mini-cards">
        {enabled.map((item) => (
          <MetricCard
            key={item}
            label={`${protocolLabel(item)} онлайн`}
            value={String(connected(item))}
            sub={item === 'openvpn' ? 'активных сессий' : `из ${data[`total_${item}_peers`]} пиров`}
            icon={METRIC_LOOK[item].icon}
            accent={METRIC_LOOK[item].accent}
          />
        ))}
      </div>

      <div className="tg-mini-cards">
        <SecondaryMetric label="Всего онлайн" value={totalOnline} icon={Shield} sub="по всем протоколам" />
        <SecondaryMetric label="Конфиги" value={data.total_configs} icon={FileKey} sub="перейти к списку" to="/configs" />
      </div>

      {data.server_ip && (
        <Card>
          <CardContent className="p-3.5">
            <div className="flex items-start justify-between gap-2">
              <span className="text-xs font-medium uppercase tracking-wide text-muted-foreground">IP сервера</span>
              <div className="rounded-md bg-muted p-1.5 text-amber-600 dark:text-amber-500">
                <Server size={15} aria-hidden />
              </div>
            </div>
            <div className="mt-2">
              <CopyableServerIp ip={data.server_ip} />
            </div>
          </CardContent>
        </Card>
      )}

      <div className="space-y-3">
        <MiniListToolbar
          search={search}
          onSearchChange={setSearch}
          searchPlaceholder="Поиск по имени клиента…"
          protocol={protocol}
          onProtocolChange={setProtocol}
          protocolCounts={{ all: totalOnline, ...Object.fromEntries(enabled.map((item) => [item, connected(item)])) }}
        />
        {totalOnline === 0 ? (
          <Card>
            <CardContent className="p-4">
              <EmptyConnections label="Нет активных подключений" />
            </CardContent>
          </Card>
        ) : visible === 0 ? (
          <FilterEmptyState onReset={resetFilters} />
        ) : (
          shown
            .filter(({ rows }) => rows.length > 0)
            .map(({ item, rows }) => (
              <Card key={item}>
                <CardHeader className="pb-2">
                  <div className="flex items-center justify-between gap-2">
                    <CardTitle className="text-base">{protocolLabel(item)}</CardTitle>
                    <Badge variant="success">{rows.length}</Badge>
                  </div>
                </CardHeader>
                <CardContent className="space-y-2">
                  {rows.map((row) => (
                    <div key={row.key} className="tg-mini-list-item tg-mini-list-item-stack">
                      <div className="flex w-full items-center justify-between gap-2">
                        <span className="truncate font-medium">{row.name}</span>
                        <Badge variant="outline">{row.node}</Badge>
                      </div>
                      <span className="text-xs text-muted-foreground tabular-nums">
                        ↓ {formatBytes(row.rx)} · ↑ {formatBytes(row.tx)}
                      </span>
                    </div>
                  ))}
                </CardContent>
              </Card>
            ))
        )}
      </div>
    </div>
  )
}

function EmptyConnections({ label }: { label: string }) {
  return (
    <div className="tg-mini-empty-inline">
      <WifiOff size={18} className="text-muted-foreground" aria-hidden />
      <p className="text-sm text-muted-foreground">{label}</p>
    </div>
  )
}
