import { useCallback, useEffect, useState } from 'react'
import { CheckCircle2, RefreshCw, Rss, TriangleAlert } from 'lucide-react'
import { Link } from 'react-router-dom'
import {
  checkSubscriptionRoute,
  getSubscriptionSettings,
  updateSubscriptionSettings,
  type AddressOrder,
  type SubscriptionSettings,
} from '@/api/subscriptions'
import { updateFeatureToggles } from '@/api/client'
import InstallCommand from '@/components/settings/InstallCommand'
import SettingsAlert from '@/components/settings/SettingsAlert'
import {
  SettingsCard,
  SettingsCardContent,
  SettingsCardDescription,
  SettingsCardHeader,
  SettingsCardTitle,
} from '@/components/settings/SettingsCard'
import ToggleRow from '@/components/settings/ToggleRow'
import { ADDRESS_ORDERS } from '@/components/subscriptions/addressOrder'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@/components/ui/select'
import Spinner from '@/components/ui/Spinner'
import { useFeatureModules } from '@/context/FeatureModulesContext'
import { useNotifications } from '@/context/NotificationContext'
import { formatDateTime } from '@/lib/datetime'

const HOURS = [1, 3, 6, 12, 24, 72, 168]
/** Причины, которые исправляет команда на сервере: для них инструкция сразу раскрыта. */
const FIXED_BY_COMMAND = ['no_route', 'auth']

const hoursLabel = (hours: number) => (hours % 24 === 0 ? `Раз в ${hours / 24} сут.` : `Раз в ${hours} ч`)
const messageOf = (err: unknown, fallback: string) => (err instanceof Error ? err.message : fallback)

export default function SubscriptionsTab() {
  const { success, error: notifyError } = useNotifications()
  const { refresh } = useFeatureModules()
  const [settings, setSettings] = useState<SubscriptionSettings | null>(null)
  const [address, setAddress] = useState('')
  const [loadError, setLoadError] = useState<string | null>(null)
  const [busy, setBusy] = useState<'toggle' | 'save' | 'check' | null>(null)

  const apply = (next: SubscriptionSettings) => {
    setSettings(next)
    setAddress(next.base_url)
  }

  const load = useCallback(() => {
    setLoadError(null)
    getSubscriptionSettings()
      .then(apply)
      .catch((err) => setLoadError(messageOf(err, 'Ошибка загрузки')))
  }, [])

  useEffect(load, [load])

  const run = async (kind: NonNullable<typeof busy>, action: () => Promise<void>) => {
    setBusy(kind)
    try {
      await action()
    } catch (err) {
      notifyError(messageOf(err, 'Не удалось выполнить действие'))
    } finally {
      setBusy(null)
    }
  }

  const toggle = (enabled: boolean) =>
    run('toggle', async () => {
      await updateFeatureToggles({ subscriptions: enabled })
      apply(enabled ? await checkSubscriptionRoute() : await getSubscriptionSettings())
      await refresh()
      success(enabled ? 'Подписки включены' : 'Подписки выключены')
    })

  const saveAddress = () =>
    run('save', async () => {
      const saved = await updateSubscriptionSettings({ base_url: address })
      apply(saved)
      if (saved.enabled) apply(await checkSubscriptionRoute())
      success('Адрес сохранён')
    })

  if (loadError) {
    return (
      <div className="space-y-3">
        <SettingsAlert variant="danger" title="Не удалось загрузить настройки подписок">
          {loadError}
        </SettingsAlert>
        <Button type="button" variant="outline" size="sm" onClick={load}>
          Повторить
        </Button>
      </div>
    )
  }
  if (!settings) return <Spinner label="Загрузка настроек подписок..." className="py-12" />

  const { check } = settings
  return (
    <div className="space-y-4">
      <SettingsCard>
        <SettingsCardHeader className="pb-3">
          <SettingsCardTitle className="flex items-center gap-2.5">
            <span className="flex h-9 w-9 shrink-0 items-center justify-center rounded-lg bg-primary/10 text-primary">
              <Rss size={16} aria-hidden />
            </span>
            Подписки (AZ Client)
          </SettingsCardTitle>
          <SettingsCardDescription>
            Одна ссылка на устройство: приложение само забирает новые ключи, порты и адреса выбранных узлов.
          </SettingsCardDescription>
        </SettingsCardHeader>
        <SettingsCardContent className="space-y-4">
          <ToggleRow
            id="subscriptions-enabled"
            label="Включить подписки"
            description={
              settings.enabled
                ? 'В меню слева есть раздел «Подписки»'
                : 'Пока выключено, ссылки /sub/… не отвечают, а профили в приложениях остаются как были'
            }
            checked={settings.enabled}
            disabled={busy !== null}
            onCheckedChange={(checked) => void toggle(checked)}
          />
          {settings.enabled && (
            <Button asChild variant="outline" size="sm">
              <Link to="/subscriptions">Открыть подписки</Link>
            </Button>
          )}
        </SettingsCardContent>
      </SettingsCard>

      {settings.enabled && (
        <>
          <SettingsCard>
            <SettingsCardHeader className="flex-row items-center justify-between gap-3 pb-3">
              <SettingsCardTitle>Маршрут /sub/ на сервере</SettingsCardTitle>
              {check?.ok ? (
                <Badge variant="success" className="gap-1">
                  <CheckCircle2 size={12} aria-hidden /> Готово
                </Badge>
              ) : (
                <Badge variant="warning" className="gap-1">
                  <TriangleAlert size={12} aria-hidden /> {check ? 'Не настроен' : 'Не проверен'}
                </Badge>
              )}
            </SettingsCardHeader>
            <SettingsCardContent className="space-y-3">
              {check?.ok && <p className="text-sm text-muted-foreground">{check.message}</p>}
              {check && !check.ok && (
                <SettingsAlert variant="warning" title="Приложения пока не смогут открыть ссылку">
                  {check.message}
                </SettingsAlert>
              )}
              <details
                key={check?.state ?? 'none'}
                open={!!check && FIXED_BY_COMMAND.includes(check.state)}
                className="rounded-md border px-3 py-2"
              >
                <summary className="cursor-pointer text-sm font-medium">Команда и настройка Nginx</summary>
                <InstallCommand command={settings.install_command} where="на сервере панели (SSH, root)" />
                <div className="mt-3 space-y-2 text-xs text-muted-foreground">
                  <p>
                    На домене панели или портала команда добавит в сайт одну строку. Повторять её безопасно: если
                    проверка Nginx не пройдёт, всё вернётся как было.
                  </p>
                  <p className="font-medium text-foreground">Отдельный поддомен, чтобы не показывать адрес панели:</p>
                  <ol className="list-decimal space-y-1 pl-4">
                    <li>Создайте DNS-запись A, например sub.example.com, на IP этого сервера. Порт 80 должен быть открыт.</li>
                    <li>Выполните команду выше, указав в конце этот поддомен. Сертификат она получит сама.</li>
                    <li>Впишите https://sub.example.com в поле «Публичный адрес» ниже и нажмите «Проверить».</li>
                  </ol>
                  <p>На таком адресе открывается только /sub/, на остальные пути сервер отвечает 404.</p>
                </div>
              </details>
              <div className="flex flex-wrap items-center gap-3">
                <Button
                  type="button"
                  variant="outline"
                  size="sm"
                  disabled={busy !== null}
                  onClick={() => void run('check', async () => apply(await checkSubscriptionRoute()))}
                >
                  <RefreshCw size={14} className={busy === 'check' ? 'animate-spin' : undefined} aria-hidden />
                  Проверить
                </Button>
                {check && (
                  <span className="text-xs text-muted-foreground">
                    Проверено {formatDateTime(check.checked_at)} · всего проверок: {check.count}
                  </span>
                )}
              </div>
            </SettingsCardContent>
          </SettingsCard>

          <SettingsCard>
            <SettingsCardHeader className="pb-3">
              <SettingsCardTitle>Адрес и обновление</SettingsCardTitle>
            </SettingsCardHeader>
            <SettingsCardContent className="grid gap-4 sm:grid-cols-2">
              <div className="space-y-1.5">
                <Label htmlFor="subscription-address">Публичный адрес</Label>
                <div className="flex gap-2">
                  <Input
                    id="subscription-address"
                    value={address}
                    placeholder={settings.effective_base_url || 'https://sub.example.com'}
                    onChange={(event) => setAddress(event.target.value)}
                  />
                  <Button
                    type="button"
                    disabled={busy !== null || address === settings.base_url}
                    onClick={() => void saveAddress()}
                  >
                    Сохранить
                  </Button>
                </div>
                <p className="text-xs text-muted-foreground">
                  Пусто — адрес портала или самой панели. После смены адреса старые ссылки работают, пока открывается
                  прежний домен.
                </p>
              </div>
              <div className="space-y-1.5">
                <Label htmlFor="subscription-hours">Автообновление в приложениях</Label>
                <Select
                  value={String(settings.update_hours)}
                  disabled={busy !== null}
                  onValueChange={(value) =>
                    void run('save', async () => {
                      const saved = await updateSubscriptionSettings({ update_hours: Number(value) })
                      setSettings(saved)
                      success('Интервал сохранён')
                    })
                  }
                >
                  <SelectTrigger id="subscription-hours">
                    <SelectValue />
                  </SelectTrigger>
                  <SelectContent>
                    {[...new Set([...HOURS, settings.update_hours])]
                      .sort((a, b) => a - b)
                      .map((hours) => (
                        <SelectItem key={hours} value={String(hours)}>
                          {hoursLabel(hours)}
                        </SelectItem>
                      ))}
                  </SelectContent>
                </Select>
                <p className="text-xs text-muted-foreground">
                  Ещё приложение проверяет подписку при каждом запуске.
                </p>
              </div>
              <div className="space-y-1.5 sm:col-span-2">
                <Label htmlFor="subscription-address-order">Порядок адресов</Label>
                <Select
                  value={settings.address_order}
                  disabled={busy !== null}
                  onValueChange={(value) =>
                    void run('save', async () => {
                      setSettings(await updateSubscriptionSettings({ address_order: value as AddressOrder }))
                      success('Порядок адресов сохранён')
                    })
                  }
                >
                  <SelectTrigger id="subscription-address-order">
                    <SelectValue />
                  </SelectTrigger>
                  <SelectContent>
                    {ADDRESS_ORDERS.map(({ value, label }) => (
                      <SelectItem key={value} value={value}>
                        {label}
                      </SelectItem>
                    ))}
                  </SelectContent>
                </Select>
                <p className="text-xs text-muted-foreground">
                  Первый адрес основной, остальные запасные. У отдельной подписки может быть свой порядок. Скачиваемые
                  файлы берут порядок из карточки «Адреса подключения» узла.
                </p>
              </div>
            </SettingsCardContent>
          </SettingsCard>
        </>
      )}
    </div>
  )
}
