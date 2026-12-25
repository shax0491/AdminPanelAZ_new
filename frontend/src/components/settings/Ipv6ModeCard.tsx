import { useState } from 'react'
import { ApiError, updateFeatureToggles } from '@/api/client'
import ToggleRow from '@/components/settings/ToggleRow'
import { useFeatureModules } from '@/context/FeatureModulesContext'
import { useNotifications } from '@/context/NotificationContext'
import { useIpv6Mode } from '@/hooks/useIpv6Ui'

/** Главный переключатель IPv6 панели: вверху «Настроек». Меняет только интерфейс, серверы не трогает. */
export default function Ipv6ModeCard() {
  const { refresh } = useFeatureModules()
  const { success, error: notifyError } = useNotifications()
  const enabled = useIpv6Mode()
  const [saving, setSaving] = useState(false)

  const change = async (next: boolean) => {
    setSaving(true)
    try {
      await updateFeatureToggles({ ipv6_ui: next })
      await refresh()
      success(next ? 'Режим IPv6 включён: блоки IPv6 снова в панели' : 'Режим IPv6 выключен: панель показывает только IPv4')
    } catch (err) {
      notifyError(err instanceof ApiError ? err.message : 'Не удалось сменить режим IPv6')
    } finally {
      setSaving(false)
    }
  }

  return (
    <ToggleRow
      id="ipv6-mode"
      label={`Режим IPv6 (Dual-Stack) в панели: ${enabled ? 'Вкл' : 'Выкл - только IPv4'}`}
      description={
        enabled
          ? 'Все блоки, слои и кнопки IPv6 показаны. На самом сервере IPv6 включается отдельно: Узлы → карточка узла → «Dual-Stack сервера».'
          : 'Блоки, слои и кнопки IPv6 скрыты по всей панели. Включите, чтобы вернуть их; настройки серверов от этого не меняются.'
      }
      checked={enabled}
      disabled={saving}
      onCheckedChange={(next) => void change(next)}
    />
  )
}
