import { useCallback, useEffect, useRef, useState } from 'react'
import { ExternalLink, Loader2, RefreshCw, Save } from 'lucide-react'
import {
  ApiError,
  getProxyNodeStatus,
  putProxyDestination,
  putProxyNodeStatus,
} from '@/api/client'
import SettingsAlert from '@/components/settings/SettingsAlert'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { useNotifications } from '@/context/NotificationContext'
import type { Node, NodeSyncGroup, ProxyStatusResponse } from '@/types'
import { AZ_PROXY_SH_DOCS_URL } from '@/lib/docsUrls'

/** AntiZapret upstream docs — admin installs proxy.sh manually; panel never does. */
export { AZ_PROXY_SH_DOCS_URL } from '@/lib/docsUrls'

type ProxyNodePanelProps = {
  node: Node
  nodes?: Node[]
  syncGroups?: NodeSyncGroup[]
  onUpdated?: () => void | Promise<void>
}

export default function ProxyNodePanel({
  node,
  onUpdated,
}: ProxyNodePanelProps) {
  const { success, error: notifyError } = useNotifications()
  const [status, setStatus] = useState<ProxyStatusResponse | null>(null)
  const [loading, setLoading] = useState(true)
  const [saving, setSaving] = useState(false)
  const [destination, setDestination] = useState(node.destination_ip ?? '')
  const destinationTouchedRef = useRef(false)

  const applyStatus = useCallback(
    (payload: ProxyStatusResponse, { forceDestination = false } = {}) => {
      setStatus(payload)
      if (
        payload.destination_ip != null &&
        (forceDestination || !destinationTouchedRef.current)
      ) {
        setDestination(payload.destination_ip)
        destinationTouchedRef.current = false
      }
    },
    [],
  )

  const loadStatus = useCallback(async () => {
    setLoading(true)
    try {
      applyStatus(await getProxyNodeStatus(node.id))
    } catch (err) {
      notifyError(err instanceof ApiError ? err.message : 'Не удалось получить статус прокси')
      setStatus(null)
    } finally {
      setLoading(false)
    }
  }, [applyStatus, node.id, notifyError])

  useEffect(() => {
    void loadStatus()
  }, [loadStatus])

  const handleRefresh = async () => {
    setLoading(true)
    try {
      applyStatus(await putProxyNodeStatus(node.id))
      await onUpdated?.()
      success('Статус прокси обновлён')
    } catch (err) {
      notifyError(err instanceof ApiError ? err.message : 'Не удалось обновить статус')
    } finally {
      setLoading(false)
    }
  }

  const handleSaveDestination = async () => {
    const trimmed = destination.trim()
    if (!trimmed) {
      notifyError('Укажите DESTINATION IP')
      return
    }
    setSaving(true)
    try {
      applyStatus(await putProxyDestination(node.id, trimmed), { forceDestination: true })
      await onUpdated?.()
      success('DESTINATION обновлён')
    } catch (err) {
      notifyError(err instanceof ApiError ? err.message : 'Не удалось сохранить DESTINATION')
    } finally {
      setSaving(false)
    }
  }

  const showProxyShWarning = Boolean(status && !status.installed)

  return (
    <div
      className={
        showProxyShWarning
          ? 'space-y-3 rounded-lg border border-amber-500/25 bg-amber-500/5 p-3'
          : 'space-y-3 rounded-lg border p-3'
      }
    >
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex flex-wrap items-center gap-2">
          <p className="text-sm font-medium">Прокси (proxy_agent)</p>
          {status && (
            <Badge
              variant={status.installed ? 'default' : 'outline'}
              className="text-[10px]"
              title="Где на прокси найдены правила проброса на VPN-узел"
            >
              {status.installed ? `Правила активны: ${status.backend ?? 'iptables'}` : 'Правила проброса не найдены'}
            </Badge>
          )}
        </div>
        <Button
          type="button"
          variant="outline"
          size="sm"
          disabled={loading || saving}
          onClick={() => void handleRefresh()}
        >
          {loading ? <Loader2 size={14} className="animate-spin" /> : <RefreshCw size={14} />}
          Статус
        </Button>
      </div>

      {loading && !status ? (
        <p className="flex items-center gap-2 text-xs text-muted-foreground">
          <Loader2 size={14} className="animate-spin" />
          Загрузка статуса…
        </p>
      ) : (
        <>
          {showProxyShWarning && (
            <SettingsAlert variant="warning" title="На сервере нет правил проброса на VPN-узел">
              Это нужно, только если узел пересылает трафик как классический RU-прокси AntiZapret.
              Если он используется исключительно как фронт пула автопереключения (dnat_front),
              предупреждение можно игнорировать. Иначе установите прокси сами по инструкции
              AntiZapret, затем обновите статус. Панель не ставит и не запускает proxy.sh.{' '}
              <a
                href={AZ_PROXY_SH_DOCS_URL}
                target="_blank"
                rel="noopener noreferrer"
                className="inline-flex items-center gap-1 font-medium underline underline-offset-2"
              >
                Настроить прокси-сервер
                <ExternalLink size={12} />
              </a>
            </SettingsAlert>
          )}

          {status?.detail && (
            <p className="text-xs text-muted-foreground">{status.detail}</p>
          )}

          {status?.persisted === false && (
            <SettingsAlert variant="warning" title="DESTINATION не сохранён после перезагрузки">
              {status.warn ??
                'Правила применены, но netfilter-persistent save не подтвердил сохранение: после перезагрузки прокси-сервера DESTINATION может вернуться к прежнему. Сохраните правила вручную.'}
            </SettingsAlert>
          )}

          <div className="grid gap-2">
            <Label htmlFor={`proxy-dest-${node.id}`}>DESTINATION IP</Label>
            <div className="flex flex-wrap gap-2">
              <Input
                id={`proxy-dest-${node.id}`}
                value={destination}
                onChange={(e) => {
                  destinationTouchedRef.current = true
                  setDestination(e.target.value)
                }}
                placeholder="x.x.x.x"
                className="font-mono text-xs"
                disabled={saving}
              />
              <Button
                type="button"
                size="sm"
                disabled={saving || loading}
                onClick={() => void handleSaveDestination()}
              >
                {saving ? (
                  <Loader2 size={14} className="animate-spin" />
                ) : (
                  <Save size={14} />
                )}
                Сохранить
              </Button>
            </div>
            <p className="text-xs text-muted-foreground">
              Меняет целевой IP в правилах {status?.backend ?? 'iptables'} на RU-прокси.
            </p>
          </div>

          {status?.rules && status.rules.length > 0 && (
            <details className="text-xs">
              <summary className="cursor-pointer font-medium">Активные DNAT-правила nftables: {status.rules.length}</summary>
              <ul className="mt-1 grid gap-x-4 font-mono text-[11px] text-muted-foreground sm:grid-cols-2">
                {status.rules.map((rule) => (
                  <li key={`${rule.proto}-${rule.port}-${rule.to}`}>
                    {rule.proto} {rule.port} → {rule.to}
                  </li>
                ))}
              </ul>
            </details>
          )}

          {(status?.destination_ip || node.destination_ip) && (
            <p className="font-mono text-[11px] text-muted-foreground">
              Кэш панели: {status?.destination_ip ?? node.destination_ip ?? '—'}
            </p>
          )}
        </>
      )}
    </div>
  )
}
