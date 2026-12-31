import { useCallback, useEffect, useState } from 'react'
import { CheckCircle2, RefreshCw, Rss, TriangleAlert } from 'lucide-react'
import { Link } from 'react-router-dom'
import {
  checkSubscriptionRoute,
  getSubscriptionSettings,
  updateSubscriptionSettings,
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
/** Причины, которые исправляет команда на сервере; остальные — DNS, сертификат, правила сайта. */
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
              {check && FIXED_BY_COMMAND.includes(check.state) && (
                <div>
                  <InstallCommand command={settings.install_command} where="на сервере панели (SSH, root)" />
                  <p className="mt-2 text-xs text-muted-foreground">
                    Команда добавит в сайт Nginx одну строку и сама вернёт всё назад, если проверка конфигурации не
                    пройдёт. После неё нажмите «Проверить».
                  </p>
                </div>
              )}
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
            </SettingsCardContent>
          </SettingsCard>
        </>
      )}
    </div>
  )
}
