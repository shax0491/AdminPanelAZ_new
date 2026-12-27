import { useCallback, useEffect, useState } from 'react'
import { Copy, Download, Eye, FileText, Link2, RefreshCw } from 'lucide-react'
import {
  ApiError,
  getRoutingResultContent,
  getRoutingResults,
} from '@/api/client'
import { useIpv6Status } from '@/components/dashboard/Ipv6Badge'
import { useIpv6Visible } from '@/hooks/useIpv6Ui'
import AppDialog from '@/components/shared/AppDialog'
import Spinner from '@/components/ui/Spinner'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Textarea } from '@/components/ui/textarea'
import { useFeatureModules } from '@/context/FeatureModulesContext'
import { useNotifications } from '@/context/NotificationContext'
import { createLatestRequest } from '@/lib/latestRequest'
import { publicApiUrl } from '@/lib/panelBase'
import { triggerFileDownload } from '@/lib/triggerFileDownload'
import { cn } from '@/lib/utils'
import type { RouteResultFileEntry } from '@/types'

// Шлюз у каждого протокола свой (свой интерфейс на сервере): маршрут на чужой шлюз уйдёт не в тот туннель.
// При ALTERNATIVE_CLIENT_IP вместо 10.29 будет 172.29 — в файлах адрес уже подставлен правильно.
const KEENETIC_DNS =
  'DNS_IP_1 и DNS_IP_2 замените на DNS-серверы, прописанные в роутере (например 1.1.1.1 и 8.8.8.8): запросы к ним пойдут в туннель, и ответит DNS AntiZapret.'

const KEENETIC_IPV6 = 'В Keenetic на вкладке IPv6-маршруты нет кнопки импорта из файла: либо добавьте одну подсеть fd00:30::/64 кнопкой «+ Добавить», либо вставьте скопированные команды разом в веб-консоль http://192.168.1.1/a (последняя команда сохраняет конфигурацию). Работает при IPv6-режиме c и профиле клиента dual; включает fd00:30::/64 и подсети из include-ips6.'

const ROUTER_META: Record<
  string,
  { label: string; initial: string; hint: string; howto: string }
> = {
  keenetic_wg: {
    label: 'Keenetic', initial: 'K', hint: 'WireGuard / AmneziaWG 1.5',
    howto: 'Шлюз 10.29.8.1 (интерфейс WireGuard). Импорт: Маршрутизация → Импорт маршрутов, интерфейс — подключение WireGuard. ' + KEENETIC_DNS,
  },
  mikrotik_wg: {
    label: 'MikroTik', initial: 'M', hint: 'WireGuard / AmneziaWG 1.5',
    howto: 'Шлюз 10.29.8.1. Вставьте строки в терминал MikroTik (New Terminal).',
  },
  tplink_ovpn: {
    label: 'TP-Link', initial: 'T', hint: 'OpenVPN',
    howto: 'Строки route добавьте в конец .ovpn-файла перед загрузкой в роутер (VPN-клиент → OpenVPN).',
  },
  tplink_wg: {
    label: 'TP-Link (WireGuard)', initial: 'TW', hint: 'WireGuard: строка AllowedIPs',
    howto: 'Замените строку AllowedIPs в WireGuard-конфиге на эту и загрузите конфиг в роутер (VPN-клиент → WireGuard). AmneziaWG 2/3 штатная прошивка TP-Link не поддерживает.',
  },
  keenetic_awg2: {
    label: 'Keenetic (AmneziaWG 2)', initial: 'K2', hint: 'AmneziaWG 2',
    howto: 'Шлюз 10.29.9.1 (свой у AmneziaWG 2). Импорт: Маршрутизация → Импорт маршрутов, интерфейс — подключение AmneziaWG 2. ' + KEENETIC_DNS,
  },
  mikrotik_awg2: {
    label: 'MikroTik (AmneziaWG 2)', initial: 'M2', hint: 'AmneziaWG 2',
    howto: 'Шлюз 10.29.9.1. Вставьте строки в терминал MikroTik.',
  },
  keenetic_awg3: {
    label: 'Keenetic (AmneziaWG 3)', initial: 'K3', hint: 'AmneziaWG 3',
    howto: 'Шлюз 10.9.0.1 (свой у AmneziaWG 3). Импорт: Маршрутизация → Импорт маршрутов, интерфейс — подключение AmneziaWG 3. ' + KEENETIC_DNS,
  },
  mikrotik_awg3: {
    label: 'MikroTik (AmneziaWG 3)', initial: 'M3', hint: 'AmneziaWG 3',
    howto: 'Шлюз 10.9.0.1. Вставьте строки в терминал MikroTik.',
  },
  keenetic_wg6: {
    label: 'Keenetic (IPv6)', initial: 'K6', hint: 'WireGuard / AmneziaWG 1.5, IPv6',
    howto: 'Шлюз fd29:8::1. ' + KEENETIC_IPV6,
  },
  keenetic_awg2_6: {
    label: 'Keenetic (AmneziaWG 2 IPv6)', initial: 'K26', hint: 'AmneziaWG 2, IPv6',
    howto: 'Шлюз fd29:9::1. ' + KEENETIC_IPV6,
  },
  keenetic_awg3_6: {
    label: 'Keenetic (AmneziaWG 3 IPv6)', initial: 'K36', hint: 'AmneziaWG 3, IPv6',
    howto: 'Шлюз fd29:7::1. ' + KEENETIC_IPV6,
  },
  mikrotik_wg6: {
    label: 'MikroTik (IPv6)', initial: 'M6', hint: 'WireGuard / AmneziaWG 1.5, IPv6',
    howto: 'Шлюз fd29:8::1. Вставьте строки в терминал MikroTik; работает при IPv6-режиме c и профиле клиента dual.',
  },
}

const PUBLIC_SLUGS: Record<string, string> = {
  keenetic_wg: 'keenetic',
  mikrotik_wg: 'mikrotik',
  tplink_ovpn: 'tplink',
  tplink_wg: 'tplink-wg',
  keenetic_awg2: 'keenetic-awg2',
  mikrotik_awg2: 'mikrotik-awg2',
  keenetic_awg3: 'keenetic-awg3',
  mikrotik_awg3: 'mikrotik-awg3',
  keenetic_wg6: 'keenetic-ipv6',
  keenetic_awg2_6: 'keenetic-awg2-ipv6',
  keenetic_awg3_6: 'keenetic-awg3-ipv6',
  mikrotik_wg6: 'mikrotik-ipv6',
}

// Same filenames as backend RESULT_FILES; a router key the node does not report yet
// (older node code) still shows its row, marked as not ready.
const ROUTER_FILENAMES: Record<string, string> = {
  keenetic_wg: 'keenetic-wireguard-routes.txt',
  mikrotik_wg: 'mikrotik-wireguard-routes.txt',
  tplink_ovpn: 'tp-link-openvpn-routes.txt',
  tplink_wg: 'tp-link-wireguard-allowedips.txt',
  keenetic_awg2: 'keenetic-amneziawg2-routes.txt',
  mikrotik_awg2: 'mikrotik-amneziawg2-routes.txt',
  keenetic_awg3: 'keenetic-amneziawg3-routes.txt',
  mikrotik_awg3: 'mikrotik-amneziawg3-routes.txt',
  keenetic_wg6: 'keenetic-wireguard-routes6.txt',
  keenetic_awg2_6: 'keenetic-amneziawg2-routes6.txt',
  keenetic_awg3_6: 'keenetic-amneziawg3-routes6.txt',
  mikrotik_wg6: 'mikrotik-wireguard-routes6.txt',
}

// В Keenetic на вкладке IPv6-маршрутов нет импорта из файла: команды вставляются целиком в веб-консоль http://192.168.1.1/a
const KEENETIC_CLI_KEYS = new Set(['keenetic_wg6', 'keenetic_awg2_6', 'keenetic_awg3_6'])

/** Карточка видна, пока в «Модулях» включён хотя бы один из её протоколов. */
export function isRouteCardEnabled(key: string, isEnabled: (feature: string) => boolean): boolean {
  if (key.startsWith('tplink_ovpn')) return isEnabled('openvpn')
  if (key.includes('_awg2')) return isEnabled('awg2')
  if (key.includes('_awg3')) return isEnabled('awg3')
  if (key === 'tplink_wg') return isEnabled('wireguard')
  return isEnabled('wireguard') || isEnabled('amneziawg')
}

/** Подставляет свой интерфейс/шлюз вместо шлюза слоя в строках `ipv6 route <prefix> <gw> auto`. */
export function applyKeeneticTarget(content: string, target: string): string {
  if (!target) return content
  return content.replace(/^(ipv6 route \S+) \S+( auto)$/gm, `$1 ${target}$2`)
}

function withMissingRouterFiles(files: RouteResultFileEntry[]): RouteResultFileEntry[] {
  const present = new Set(files.map((f) => f.key))
  const missing = Object.keys(PUBLIC_SLUGS)
    .filter((key) => !present.has(key))
    .map((key) => ({ key, filename: ROUTER_FILENAMES[key] ?? '', exists: false, line_count: 0 }))
  return [...files, ...missing]
}

function buildPublicRouteUrl(key: string): string | null {
  const slug = PUBLIC_SLUGS[key]
  if (!slug) return null
  return publicApiUrl(`/public/route-download/${slug}`)
}

interface RouteResultsPanelProps {
  showPublicLinks?: boolean
}

function RouterFileRow({
  file,
  showPublicLinks,
  downloading,
  onDownload,
  onPreview,
  onCopyLink,
  onCopyCli,
}: {
  file: RouteResultFileEntry
  onCopyCli: (target: string) => void
  showPublicLinks: boolean
  downloading: boolean
  onDownload: () => void
  onPreview: () => void
  onCopyLink: () => void
}) {
  const meta = ROUTER_META[file.key]
  const ready = file.exists
  const [cliTarget, setCliTarget] = useState('')

  return (
    <li
      className={cn(
        'rounded-lg border border-border/70 bg-card/50 p-3 transition-colors hover:bg-muted/30',
        !ready && 'opacity-75',
      )}
    >
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="flex min-w-0 items-center gap-3">
          <div
            className={cn(
              'flex h-10 w-10 shrink-0 items-center justify-center rounded-lg text-sm font-semibold',
              ready ? 'bg-primary/10 text-primary' : 'bg-muted text-muted-foreground',
            )}
          >
            {meta?.initial ?? '?'}
          </div>
          <div className="min-w-0">
            <div className="flex flex-wrap items-center gap-2">
              <span className="font-medium">{meta?.label ?? file.filename}</span>
              <Badge variant={ready ? 'success' : 'secondary'} className="text-[10px]">
                {ready ? 'Готов' : 'Нет файла'}
              </Badge>
            </div>
            <p className="text-xs text-muted-foreground">
              {ready ? `${file.line_count} строк` : 'Сгенерируйте в «Маршрутизация»'}
              {meta?.hint ? ` · ${meta.hint}` : ''}
            </p>
            {meta?.howto && <p className="mt-1 text-xs text-muted-foreground">{meta.howto}</p>}
          </div>
        </div>

        <div className="flex flex-wrap gap-2">
          <Button size="sm" className="gap-1.5" disabled={!ready || downloading} onClick={onDownload}>
            <Download size={14} />
            {downloading ? '…' : 'Скачать'}
          </Button>
          <Button size="sm" variant="outline" className="gap-1.5" disabled={!ready} onClick={onPreview}>
            <Eye size={14} />
            Просмотр
          </Button>
          {KEENETIC_CLI_KEYS.has(file.key) && (
            <div className="flex w-full flex-wrap items-center gap-2">
              <input
                className="h-8 w-44 rounded-md border border-input bg-background px-2 text-xs"
                placeholder="Интерфейс или шлюз (по умолчанию шлюз слоя)"
                title="Например Wireguard0; пусто — шлюз слоя из файла"
                value={cliTarget}
                onChange={(e) => setCliTarget(e.target.value.trim())}
              />
              <Button size="sm" variant="secondary" className="gap-1.5" disabled={!ready} onClick={() => onCopyCli(cliTarget)}>
                <Copy size={14} />
                Скопировать команды для 192.168.1.1/a
              </Button>
            </div>
          )}
          {showPublicLinks && PUBLIC_SLUGS[file.key] && (
            <Button size="sm" variant="secondary" className="gap-1.5" disabled={!ready} onClick={onCopyLink}>
              <Copy size={14} />
              Ссылка
            </Button>
          )}
        </div>
      </div>
    </li>
  )
}

export default function RouteResultsPanel({ showPublicLinks = false }: RouteResultsPanelProps) {
  const { error: notifyError, success } = useNotifications()
  const { isEnabled } = useFeatureModules()
  const ipv6Off = !useIpv6Visible(useIpv6Status()?.enabled)
  const [files, setFiles] = useState<RouteResultFileEntry[]>([])
  const [loading, setLoading] = useState(true)
  const [refreshing, setRefreshing] = useState(false)
  const [previewKey, setPreviewKey] = useState<string | null>(null)
  const [previewContent, setPreviewContent] = useState('')
  const [previewFilename, setPreviewFilename] = useState('')
  const [previewLoading, setPreviewLoading] = useState(false)
  const [downloadingKey, setDownloadingKey] = useState<string | null>(null)
  // Предпросмотр относится к конкретному файлу: догоняющий ответ прежнего файла игнорируется.
  const [latestPreview] = useState(() => createLatestRequest<string | null>(null))

  const triggerDownload = (content: string, filename: string) => {
    triggerFileDownload(content, filename)
  }

  const downloadFile = async (key: string) => {
    setDownloadingKey(key)
    try {
      const result = await getRoutingResultContent(key)
      triggerDownload(result.content, result.filename)
      success(`Скачан: ${result.filename}`)
    } catch (err) {
      notifyError(err instanceof ApiError ? err.message : 'Не удалось скачать файл')
    } finally {
      setDownloadingKey(null)
    }
  }

  const load = useCallback(
    async (manual = false) => {
      if (manual) setRefreshing(true)
      else setLoading(true)
      try {
        const result = await getRoutingResults()
        setFiles(withMissingRouterFiles(result.files))
      } catch (err) {
        notifyError(err instanceof ApiError ? err.message : 'Не удалось загрузить файлы маршрутов')
      } finally {
        setLoading(false)
        setRefreshing(false)
      }
    },
    [notifyError],
  )

  useEffect(() => {
    void load()
  }, [load])

  const openPreview = async (key: string) => {
    latestPreview.reset(key)
    const isCurrent = latestPreview.begin()
    setPreviewKey(key)
    setPreviewLoading(true)
    setPreviewContent('')
    try {
      const result = await getRoutingResultContent(key)
      if (!isCurrent()) return
      setPreviewContent(result.content)
      setPreviewFilename(result.filename)
    } catch (err) {
      // Ошибка прежнего файла не должна закрывать диалог текущего.
      if (!isCurrent()) return
      notifyError(err instanceof ApiError ? err.message : 'Ошибка загрузки файла')
      setPreviewKey(null)
    } finally {
      if (isCurrent()) setPreviewLoading(false)
    }
  }

  const downloadPreview = () => {
    if (!previewContent || !previewFilename) return
    triggerDownload(previewContent, previewFilename)
  }

  const copyCliCommands = async (key: string, target: string) => {
    try {
      const { content } = await getRoutingResultContent(key)
      await navigator.clipboard.writeText(applyKeeneticTarget(content, target))
      success('Команды скопированы — вставьте в веб-консоль Keenetic: http://192.168.1.1/a')
    } catch {
      notifyError('Не удалось скопировать команды')
    }
  }

  const copyPublicLink = async (key: string) => {
    const url = buildPublicRouteUrl(key)
    if (!url) return
    try {
      await navigator.clipboard.writeText(url)
      success('Ссылка скопирована — отправьте клиенту')
    } catch {
      notifyError('Не удалось скопировать ссылку')
    }
  }

  const previewPublicUrl = previewKey ? buildPublicRouteUrl(previewKey) : null
  const routerFiles = files.filter(
    (f) =>
      PUBLIC_SLUGS[f.key] &&
      !(ipv6Off && PUBLIC_SLUGS[f.key].endsWith('-ipv6')) &&
      isRouteCardEnabled(f.key, isEnabled),
  )
  const readyCount = routerFiles.filter((f) => f.exists).length

  if (loading) {
    return <Spinner label="Загрузка файлов..." className="py-6" />
  }

  return (
    <div className="mt-auto space-y-3 rounded-lg border border-border/70 bg-muted/15 p-3">
      <div className="flex flex-wrap items-start justify-between gap-2">
        <div className="flex min-w-0 items-start gap-2.5">
          <span className="flex h-8 w-8 shrink-0 items-center justify-center rounded-lg bg-primary/10 text-primary">
            <FileText size={14} aria-hidden />
          </span>
          <div className="min-w-0">
            <div className="flex flex-wrap items-center gap-2">
              <p className="text-sm font-semibold">Готовые конфиги</p>
              {routerFiles.length > 0 && (
                <Badge variant={readyCount > 0 ? 'success' : 'secondary'} className="text-[10px]">
                  {readyCount}/{routerFiles.length}
                </Badge>
              )}
            </div>
            <p className="text-xs text-muted-foreground">
              {readyCount > 0
                ? 'Файлы с активного узла — скачайте или отправьте клиенту'
                : 'Появятся после маршрутизации на активном узле'}
            </p>
          </div>
        </div>
        <Button size="sm" variant="outline" className="shrink-0 gap-1.5" disabled={refreshing} onClick={() => void load(true)}>
          <RefreshCw size={14} className={refreshing ? 'animate-spin' : ''} />
          Обновить
        </Button>
      </div>

      {routerFiles.length === 0 ? (
        <div className="flex flex-col items-center justify-center rounded-lg border border-dashed border-muted-foreground/20 bg-card/30 px-4 py-8 text-center">
          <FileText className="mb-2 h-8 w-8 text-muted-foreground/70" />
          <p className="text-sm font-medium">Файлы ещё не готовы</p>
          <p className="mt-1 max-w-xs text-xs text-muted-foreground">
            Сначала примените маршрутизацию в разделе «Маршрутизация»
          </p>
        </div>
      ) : (
        <ul className="space-y-2">
          {routerFiles.map((file) => (
            <RouterFileRow
              key={file.key}
              file={file}
              showPublicLinks={showPublicLinks}
              downloading={downloadingKey === file.key}
              onDownload={() => void downloadFile(file.key)}
              onPreview={() => void openPreview(file.key)}
              onCopyLink={() => void copyPublicLink(file.key)}
              onCopyCli={(target) => void copyCliCommands(file.key, target)}
            />
          ))}
        </ul>
      )}

      {showPublicLinks && readyCount > 0 && (
        <p className="flex items-start gap-1.5 rounded-lg border bg-card/40 px-2.5 py-2 text-xs text-muted-foreground">
          <Link2 size={12} className="mt-0.5 shrink-0" />
          «Ссылка» копирует адрес — клиент скачает файл без входа в панель.
        </p>
      )}

      <AppDialog
        open={previewKey != null}
        onOpenChange={(open) => {
          if (!open) setPreviewKey(null)
        }}
        title={ROUTER_META[previewKey ?? '']?.label || previewFilename || 'Файл маршрутов'}
        description={previewFilename ? `Файл: ${previewFilename}` : undefined}
        className="max-w-4xl w-[min(90vw,56rem)]"
        contentClassName="max-h-[85vh] overflow-y-auto"
        footer={
          <>
            <Button variant="outline" onClick={() => setPreviewKey(null)}>
              Закрыть
            </Button>
            {showPublicLinks && previewPublicUrl && previewKey && (
              <Button variant="outline" onClick={() => void copyPublicLink(previewKey)}>
                <Copy size={14} />
                Ссылка
              </Button>
            )}
            <Button onClick={downloadPreview} disabled={!previewContent} className="gap-1.5">
              <Download size={14} />
              Скачать
            </Button>
          </>
        }
      >
        {previewLoading ? (
          <Spinner label="Загрузка..." className="py-12" />
        ) : (
          <Textarea
            value={previewContent}
            readOnly
            className="min-h-[24rem] max-h-[50vh] resize-y font-mono text-xs"
          />
        )}
      </AppDialog>
    </div>
  )
}
