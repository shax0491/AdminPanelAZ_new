import { useCallback, useEffect, useState, type ReactNode } from 'react'
import { Copy, Pencil, Plus, QrCode, RefreshCw, Rss, Trash2 } from 'lucide-react'
import {
  createSubscription,
  deleteSubscription,
  getSubscriptionCandidates,
  getSubscriptionNodes,
  getSubscriptionPreview,
  getSubscriptionQr,
  getSubscriptions,
  rotateSubscription,
  updateSubscription,
  type AddressMode,
  type AddressOrder,
  type NodeAddresses,
  type Subscription,
  type SubscriptionAuto,
  type SubscriptionCandidate,
  type SubscriptionItem,
  type SubscriptionNode,
  type SubscriptionPreview,
} from '@/api/subscriptions'
import SettingsAlert from '@/components/settings/SettingsAlert'
import AppDialog from '@/components/shared/AppDialog'
import { ConfirmDialogHost } from '@/components/shared/ConfirmDialog'
import { ADDRESS_KIND_LABEL, ADDRESS_MODES, ADDRESS_ORDERS } from '@/components/subscriptions/addressOrder'
import AutoPicker from '@/components/subscriptions/AutoPicker'
import NodeList, { type NodeOption } from '@/components/subscriptions/NodeList'
import ProfilePicker from '@/components/subscriptions/ProfilePicker'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import DatePickerField from '@/components/ui/DatePickerField'
import EmptyState from '@/components/ui/EmptyState'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@/components/ui/select'
import Spinner from '@/components/ui/Spinner'
import { Switch } from '@/components/ui/switch'
import { useConfirmDialog } from '@/hooks/useConfirmDialog'
import { copyText } from '@/lib/clipboard'
import { formatDateTime } from '@/lib/datetime'
import { formatLocalDate, parseLocalDate } from '@/lib/trafficPeriod'

const STATE = {
  active: { label: 'Работает', variant: 'success' },
  disabled: { label: 'Отключена', variant: 'secondary' },
  expired: { label: 'Срок истёк', variant: 'warning' },
} as const

const messageOf = (err: unknown) => (err instanceof Error ? err.message : 'Не удалось выполнить действие')
const profilesLabel = (n: number) => {
  const form = new Intl.PluralRules('ru').select(n)
  return `${n} ${form === 'one' ? 'профиль' : form === 'few' ? 'профиля' : 'профилей'}`
}
const isAuto = (auto: SubscriptionAuto | null, client: string, kind: string) =>
  auto !== null && auto.client_name === client && auto.kinds.includes(kind)

/** Выбранный день включительно: подписка живёт до его конца. */
const endOfDay = (day: string) => {
  const date = parseLocalDate(day)
  date?.setHours(23, 59, 59, 0)
  return date ? date.toISOString() : null
}

function EditDialog({
  subscription,
  notifyError,
  onClose,
  onSaved,
}: {
  subscription: Subscription | null
  notifyError: (message: string) => void
  onClose: () => void
  onSaved: (saved: Subscription) => void
}) {
  const [name, setName] = useState(subscription?.name ?? '')
  const [day, setDay] = useState(subscription?.expires_at ? formatLocalDate(new Date(subscription.expires_at)) : '')
  const [items, setItems] = useState<SubscriptionItem[]>(subscription?.items ?? [])
  const [auto, setAuto] = useState<SubscriptionAuto | null>(subscription?.auto ?? null)
  const [excluded, setExcluded] = useState<number[]>(subscription?.excluded_nodes ?? [])
  const [nodeOrder, setNodeOrder] = useState<number[]>(subscription?.node_order ?? [])
  const [addressOrder, setAddressOrder] = useState<AddressOrder | ''>(subscription?.address_order ?? '')
  const [addressMode, setAddressMode] = useState<AddressMode>(subscription?.address_mode ?? 'both')
  const [ownAddresses, setOwnAddresses] = useState<Record<string, NodeAddresses>>(subscription?.node_addresses ?? {})
  const [entries, setEntries] = useState<SubscriptionNode[] | null>(null)
  const [candidates, setCandidates] = useState<SubscriptionCandidate[] | null>(null)
  const [saving, setSaving] = useState(false)

  useEffect(() => {
    getSubscriptionCandidates()
      .then(setCandidates)
      .catch((err) => {
        setCandidates([])
        notifyError(messageOf(err))
      })
    getSubscriptionNodes()
      .then(setEntries)
      .catch((err) => notifyError(messageOf(err)))
  }, [notifyError])

  const clientOf = new Map((candidates ?? []).map((row) => [row.config_id, row.client_name]))
  const nodeOf = new Map((candidates ?? []).map((row) => [row.config_id, row.node_id]))
  const skipped = (nodeId: number | undefined) => auto !== null && nodeId !== undefined && excluded.includes(nodeId)
  const manual = items.filter(
    (item) => !isAuto(auto, clientOf.get(item.config_id) ?? '', item.kind) && !skipped(nodeOf.get(item.config_id)),
  )

  const covered = (candidates ?? []).flatMap((row) =>
    row.kinds
      .filter(({ kind }) => !skipped(row.node_id) && isAuto(auto, row.client_name, kind))
      .map(({ kind }) => ({ config_id: row.config_id, kind })),
  )

  const names = new Map<number, string>((candidates ?? []).map((row) => [row.node_id, row.node]))
  const option = (id: number): NodeOption => ({ id, name: names.get(id) ?? `Узел ${id}` })
  const used = new Set(manual.map((item) => nodeOf.get(item.config_id)))
  for (const row of candidates ?? [])
    if (!skipped(row.node_id) && row.kinds.some(({ kind }) => isAuto(auto, row.client_name, kind))) used.add(row.node_id)
  const rank = (id: number) => (nodeOrder.includes(id) ? nodeOrder.indexOf(id) : nodeOrder.length)
  const nodes = [...names.keys()].filter((id) => used.has(id)).sort((a, b) => rank(a) - rank(b)).map(option)

  const toggleAuto = (on: boolean) => {
    if (on) {
      const client = items.map((item) => clientOf.get(item.config_id)).find(Boolean) ?? ''
      const kinds = items.filter((item) => clientOf.get(item.config_id) === client).map((item) => item.kind)
      setAuto({ client_name: client, kinds: [...new Set(kinds)] })
      return
    }
    // Подобранное остаётся в подписке обычным выбором: выключение не должно удалить профили на устройстве
    setItems([...manual, ...covered])
    setAuto(null)
    setExcluded([])
  }

  const save = async () => {
    setSaving(true)
    try {
      const data = {
        name,
        items: manual,
        auto,
        expires_at: day ? endOfDay(day) : null,
        excluded_nodes: auto ? excluded : [],
        node_order: nodeOrder,
        address_order: addressOrder,
        address_mode: addressMode,
        node_addresses: ownAddresses,
      }
      onSaved(subscription ? await updateSubscription(subscription.id, data) : await createSubscription(data))
    } catch (err) {
      notifyError(messageOf(err))
      setSaving(false)
    }
  }

  return (
    <AppDialog
      open
      onOpenChange={(open) => !open && !saving && onClose()}
      title={subscription ? 'Изменить подписку' : 'Новая подписка'}
      description="Одна подписка — одно устройство: так её проще отозвать отдельно от остальных"
      icon={Rss}
      footer={
        <>
          <Button type="button" variant="outline" disabled={saving} onClick={onClose}>
            Отмена
          </Button>
          <Button type="button" disabled={saving || !candidates || !name.trim() || (auto ? !auto.client_name || !auto.kinds.length : !items.length)} onClick={() => void save()}>
            {subscription ? 'Сохранить' : 'Создать'}
          </Button>
        </>
      }
    >
      <div className="space-y-4">
        <div className="space-y-1.5">
          <Label htmlFor="subscription-name">Название</Label>
          <Input
            id="subscription-name"
            value={name}
            maxLength={80}
            placeholder="Мой Fold"
            onChange={(event) => setName(event.target.value)}
          />
        </div>
        <div className="space-y-1.5">
          <Label htmlFor="subscription-expires">Действует до (необязательно)</Label>
          <DatePickerField id="subscription-expires" value={day} onChange={setDay} fromDate={new Date()} />
        </div>
        <div className="space-y-1.5">
          <div className="flex items-center justify-between gap-2">
            <p className="text-sm font-medium">Добавлять новые узлы автоматически</p>
            <Switch
              checked={auto !== null}
              disabled={!candidates}
              aria-label="Добавлять новые узлы автоматически"
              onCheckedChange={toggleAuto}
            />
          </div>
          {auto && candidates && <AutoPicker candidates={candidates} value={auto} onChange={setAuto} />}
        </div>
        <div className="space-y-1.5">
          <div className="flex items-baseline justify-between gap-2">
            <p className="text-sm font-medium">Профили</p>
            <span className="text-xs text-muted-foreground">выбрано: {manual.length + covered.length}</span>
          </div>
          {candidates ? (
            <ProfilePicker
              candidates={candidates.filter((row) => !skipped(row.node_id) && row.kinds.length > 0)}
              isAuto={(client, kind) => isAuto(auto, client, kind)}
              value={manual}
              onChange={setItems}
            />
          ) : (
            <Spinner label="Загрузка профилей..." className="py-6" />
          )}
        </div>
        <div className="space-y-1.5">
          <p className="text-sm font-medium">Как подключаться</p>
          <div className="flex flex-wrap gap-1.5" role="group" aria-label="Как подключаться">
            {ADDRESS_MODES.map(({ value, label }) => (
              <Button
                key={value}
                type="button"
                size="sm"
                variant={addressMode === value ? 'default' : 'outline'}
                aria-pressed={addressMode === value}
                onClick={() => setAddressMode(value)}
              >
                {label}
              </Button>
            ))}
          </div>
          <p className="text-xs text-muted-foreground">
            Прямой: домен и IP самого узла. RU-прокси: российский сервер, который пересылает подключение на узел.
          </p>
        </div>
        {(nodes.length > 0 || (auto && excluded.length > 0)) && (
          <div className="space-y-1.5">
            <p className="text-sm font-medium">Узлы и их порядок</p>
            <p className="text-xs text-muted-foreground">
              Верхний узел идёт в приложении первым. У каждого можно выбрать свои входы и убрать лишние RU-прокси.
              {auto && ' Крестик исключает узел: остальные и будущие продолжат добавляться сами.'}
            </p>
            <NodeList
              nodes={nodes}
              onOrder={setNodeOrder}
              entries={entries}
              mode={addressMode}
              own={ownAddresses}
              onOwn={(id, value) => setOwnAddresses((prev) => ({ ...prev, [id]: value }))}
              excluded={excluded.map(option)}
              onExclude={
                auto
                  ? (id, on) => setExcluded(on ? [...excluded, id] : excluded.filter((other) => other !== id))
                  : undefined
              }
            />
          </div>
        )}
        {addressMode !== 'relay' && (
          <div className="space-y-1.5">
            <Label htmlFor="subscription-addresses">Порядок адресов</Label>
            <Select
              value={addressOrder || 'default'}
              onValueChange={(value) => setAddressOrder(value === 'default' ? '' : (value as AddressOrder))}
            >
              <SelectTrigger id="subscription-addresses">
                <SelectValue />
              </SelectTrigger>
              <SelectContent>
                <SelectItem value="default">Как в настройках подписок</SelectItem>
                {ADDRESS_ORDERS.map(({ value, label }) => (
                  <SelectItem key={value} value={value}>
                    {label}
                  </SelectItem>
                ))}
              </SelectContent>
            </Select>
          </div>
        )}
      </div>
    </AppDialog>
  )
}

function LinkDialog({
  subscription,
  settingsLink,
  onClose,
}: {
  subscription: Subscription
  settingsLink: ReactNode
  onClose: () => void
}) {
  const [qr, setQr] = useState<string | null>(null)
  const [preview, setPreview] = useState<SubscriptionPreview | null>(null)
  const [error, setError] = useState<string | null>(null)
  const { id, url } = subscription

  useEffect(() => {
    let cancelled = false
    let objectUrl: string | null = null
    if (url) {
      getSubscriptionQr(id)
        .then((blob) => {
          if (cancelled) return
          objectUrl = URL.createObjectURL(blob)
          setQr(objectUrl)
        })
        .catch((err) => !cancelled && setError(messageOf(err)))
    }
    getSubscriptionPreview(id)
      .then((data) => !cancelled && setPreview(data))
      .catch((err) => !cancelled && setError(messageOf(err)))
    return () => {
      cancelled = true
      if (objectUrl) URL.revokeObjectURL(objectUrl)
    }
  }, [id, url])

  return (
    <AppDialog
      open
      onOpenChange={(open) => !open && onClose()}
      title={subscription.name}
      description="В AZ Client: «Добавить» → «Подписка по ссылке», на телефоне можно «Подписка по QR-коду»"
      icon={QrCode}
      footer={<Button onClick={onClose}>Закрыть</Button>}
    >
      <div className="space-y-4">
        {error && <SettingsAlert variant="danger">{error}</SettingsAlert>}
        {!url && (
          <SettingsAlert variant="warning" title="Ссылку нечем показать">
            Задайте публичный адрес в {settingsLink}. Если
            адрес задан, перевыпустите ссылку.
          </SettingsAlert>
        )}
        {url && (
          <div className="mx-auto flex h-56 w-56 items-center justify-center rounded-xl bg-white p-3">
            {qr ? <img src={qr} alt="QR-код ссылки подписки" className="h-full w-full" /> : <Spinner />}
          </div>
        )}
        <div>
          <p className="mb-2 text-sm font-medium">Что получит приложение сейчас</p>
          {!preview && !error && <Spinner label="Опрашиваю узлы..." className="py-4" />}
          {preview && preview.profiles.length === 0 && preview.unavailable === 0 && (
            <p className="text-sm text-muted-foreground">В подписке нет профилей</p>
          )}
          <ul className="space-y-1.5">
            {preview?.profiles.map((profile) => (
              <li key={profile.id} className="space-y-1.5 rounded-lg border px-3 py-2 text-sm">
                <div className="flex items-center gap-2">
                  <Badge variant="outline">{profile.country ?? '—'}</Badge>
                  <span className="min-w-0 flex-1 truncate">{profile.name}</span>
                  <span className="text-xs text-muted-foreground">
                    {[
                      ...new Set(profile.addresses.map(({ kind, relay }) => (kind === 'relay' ? (relay ?? 'RU-прокси') : 'прямой'))),
                    ].join(' + ')}
                  </span>
                </div>
                <ol aria-label={`Адреса ${profile.name}`} className="space-y-0.5 text-xs text-muted-foreground">
                  {profile.addresses.map(({ address, kind }) => (
                    <li key={address} className="flex gap-2">
                      <span className="w-16 shrink-0">{ADDRESS_KIND_LABEL[kind]}</span>
                      <span className="min-w-0 break-all font-mono">{address}</span>
                    </li>
                  ))}
                </ol>
              </li>
            ))}
          </ul>
          {preview !== null && preview.unavailable > 0 && (
            <SettingsAlert variant="warning" className="mt-2">
              Сейчас не получено: {profilesLabel(preview.unavailable)}. Узел не ответил, такого файла у клиента на нём нет
              или у узла не осталось выбранных входов.
              Приложение оставит у себя прежние.
            </SettingsAlert>
          )}
        </div>
      </div>
    </AppDialog>
  )
}

type Props = {
  success: (message: string) => void
  notifyError: (message: string) => void
  /** Слово «настройках» ссылкой там, где есть куда вести. */
  settingsLink?: ReactNode
}

/** Раздел «Подписки» целиком: один и тот же в панели и в Telegram Mini App. */
export default function SubscriptionsView({ success, notifyError, settingsLink = 'настройках панели' }: Props) {
  const { confirm, dialogProps } = useConfirmDialog()
  const [list, setList] = useState<Subscription[] | null>(null)
  const [loadError, setLoadError] = useState<string | null>(null)
  const [editing, setEditing] = useState<Subscription | 'new' | null>(null)
  const [shown, setShown] = useState<Subscription | null>(null)

  const load = useCallback(() => {
    setLoadError(null)
    getSubscriptions()
      .then(setList)
      .catch((err) => setLoadError(messageOf(err)))
  }, [])
  useEffect(load, [load])

  const put = (saved: Subscription) =>
    setList((prev) =>
      prev?.some((row) => row.id === saved.id)
        ? prev.map((row) => (row.id === saved.id ? saved : row))
        : [...(prev ?? []), saved],
    )

  const act = async (action: () => Promise<void>) => {
    try {
      await action()
    } catch (err) {
      notifyError(messageOf(err))
    }
  }

  const copy = async (url: string) => {
    if (await copyText(url)) success('Ссылка скопирована. В ней доступ к VPN: отправляйте её только владельцу')
    else notifyError('Браузер не дал скопировать ссылку')
  }

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <p className="max-w-2xl text-sm text-muted-foreground">
          Ссылка с профилями выбранных узлов для AZ Client. Добавили или заменили профиль здесь — приложение заберёт его
          само.
        </p>
        <Button onClick={() => setEditing('new')}>
          <Plus size={16} aria-hidden /> Создать подписку
        </Button>
      </div>

      {loadError && (
        <SettingsAlert variant="danger" title="Не удалось загрузить подписки">
          {loadError}{' '}
          <button type="button" className="underline" onClick={load}>
            Повторить
          </button>
        </SettingsAlert>
      )}
      {!list && !loadError && <Spinner label="Загрузка подписок..." className="py-12" />}
      {list?.length === 0 && (
        <EmptyState
          icon={Rss}
          title="Подписок пока нет"
          description="Создайте подписку, выберите профили и отправьте ссылку или QR-код на устройство"
        />
      )}

      <div className="grid gap-3 lg:grid-cols-2">
        {list?.map((sub) => (
          <section key={sub.id} aria-label={sub.name} className="space-y-3 rounded-xl border bg-card p-4">
            <div className="flex items-start gap-3">
              <div className="min-w-0 flex-1 space-y-1">
                <h2 className="truncate font-semibold">{sub.name}</h2>
                <p className="text-xs text-muted-foreground">
                  {profilesLabel(sub.profile_count)}
                  {sub.address_mode !== 'both' && ` · ${ADDRESS_MODES.find(({ value }) => value === sub.address_mode)?.label.toLowerCase().replace('ru', 'RU')}`}
                  {sub.auto && ' · новые узлы сами'}
                  {sub.excluded_nodes.length > 0 && ` · исключено узлов: ${sub.excluded_nodes.length}`}
                  {' · '}
                  {sub.expires_at ? `до ${formatDateTime(sub.expires_at)}` : 'бессрочно'}
                </p>
                <p className="text-xs text-muted-foreground">
                  {sub.last_access_at
                    ? `Обновлялась ${formatDateTime(sub.last_access_at)}${sub.last_client ? ` · ${sub.last_client}` : ''}`
                    : 'Приложение ещё не подключалось'}
                </p>
              </div>
              <Badge variant={STATE[sub.state].variant}>{STATE[sub.state].label}</Badge>
              <Switch
                checked={sub.enabled}
                aria-label={`Подписка «${sub.name}» включена`}
                onCheckedChange={(enabled) => void act(async () => put(await updateSubscription(sub.id, { enabled })))}
              />
            </div>
            <div className="flex flex-wrap gap-2">
              <Button size="sm" disabled={!sub.url} onClick={() => sub.url && void copy(sub.url)}>
                <Copy size={14} aria-hidden /> Копировать ссылку
              </Button>
              <Button size="sm" variant="outline" onClick={() => setShown(sub)}>
                <QrCode size={14} aria-hidden /> QR и состав
              </Button>
              <Button size="sm" variant="outline" onClick={() => setEditing(sub)}>
                <Pencil size={14} aria-hidden /> Изменить
              </Button>
              <Button
                size="sm"
                variant="outline"
                onClick={() =>
                  confirm({
                    title: 'Перевыпустить ссылку?',
                    description: `Старая ссылка «${sub.name}» сразу перестанет работать. Профили в приложении останутся, но обновляться будут только по новой ссылке.`,
                    confirmLabel: 'Перевыпустить',
                    onConfirm: () =>
                      act(async () => {
                        put(await rotateSubscription(sub.id))
                        success('Ссылка перевыпущена')
                      }),
                  })
                }
              >
                <RefreshCw size={14} aria-hidden /> Перевыпустить ссылку
              </Button>
              <Button
                size="sm"
                variant="ghost"
                className="text-destructive"
                aria-label={`Удалить «${sub.name}»`}
                onClick={() =>
                  confirm({
                    title: 'Удалить подписку?',
                    description: `Ссылка «${sub.name}» перестанет работать. Сами VPN-профили на узлах останутся.`,
                    confirmLabel: 'Удалить',
                    destructive: true,
                    onConfirm: () =>
                      act(async () => {
                        await deleteSubscription(sub.id)
                        setList((prev) => prev?.filter((row) => row.id !== sub.id) ?? null)
                      }),
                  })
                }
              >
                <Trash2 size={14} aria-hidden />
              </Button>
            </div>
          </section>
        ))}
      </div>

      {editing && (
        <EditDialog
          subscription={editing === 'new' ? null : editing}
          notifyError={notifyError}
          onClose={() => setEditing(null)}
          onSaved={(saved) => {
            put(saved)
            if (editing === 'new') setShown(saved)
            setEditing(null)
          }}
        />
      )}
      {shown && <LinkDialog subscription={shown} settingsLink={settingsLink} onClose={() => setShown(null)} />}
      <ConfirmDialogHost dialogProps={dialogProps} />
    </div>
  )
}
