import { useCallback, useEffect, useState } from 'react'
import SubscriptionsView from '@/components/subscriptions/SubscriptionsView'
import MiniPageHeader from '@/tg-mini/components/MiniPageHeader'
import { cn } from '@/lib/utils'

export default function Subscriptions() {
  const [note, setNote] = useState<{ ok: boolean; text: string } | null>(null)
  const success = useCallback((text: string) => {
    window.Telegram?.WebApp.HapticFeedback?.notificationOccurred('success')
    setNote({ ok: true, text })
  }, [])
  const notifyError = useCallback((text: string) => setNote({ ok: false, text }), [])

  useEffect(() => {
    if (!note) return
    const timer = window.setTimeout(() => setNote(null), 4000)
    return () => window.clearTimeout(timer)
  }, [note])

  return (
    <div className="tg-mini-dashboard space-y-4">
      <MiniPageHeader title="Подписки" subtitle="Ссылки с профилями для AZ Client" />
      <SubscriptionsView success={success} notifyError={notifyError} />
      {/* поверх открытого окна: ошибка сохранения не должна прятаться под формой */}
      {note && (
        <div role={note.ok ? 'status' : 'alert'} className={cn('tg-mini-toast tg-mini-feedback text-sm', note.ok ? 'is-success' : 'is-error')}>
          {note.text}
        </div>
      )}
    </div>
  )
}
