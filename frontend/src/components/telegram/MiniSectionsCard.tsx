import { useEffect, useState } from 'react'
import { getMiniSections, saveMiniSections, type MiniSection } from '@/api/miniSections'
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card'
import Spinner from '@/components/ui/Spinner'
import { Switch } from '@/components/ui/switch'

/** Какие разделы видны в нижнем меню Mini App. Одна карточка для панели и для самого Mini App. */
export default function MiniSectionsCard({ onSaved }: { onSaved?: () => void }) {
  const [sections, setSections] = useState<MiniSection[] | null>(null)
  const [saving, setSaving] = useState(false)
  const [error, setError] = useState<string | null>(null)

  const run = async (request: Promise<{ sections: MiniSection[] }>) => {
    setError(null)
    try {
      setSections((await request).sections)
      return true
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Не удалось выполнить действие')
      return false
    }
  }
  useEffect(() => {
    void run(getMiniSections())
  }, [])

  const toggle = async (key: string, visible: boolean) => {
    if (!sections) return
    setSaving(true)
    const hidden = sections.filter((item) => (item.key === key ? !visible : !item.visible)).map((item) => item.key)
    if (await run(saveMiniSections(hidden))) onSaved?.()
    setSaving(false)
  }

  return (
    <Card>
      <CardHeader className="pb-2">
        <CardTitle className="text-base">Разделы Mini App</CardTitle>
        <CardDescription>
          Выключенный раздел пропадает из нижнего меню у администраторов. «Сводка» и «Настройки» видны всегда.
        </CardDescription>
      </CardHeader>
      <CardContent className="space-y-1">
        {error && (
          <p role="alert" className="text-sm text-destructive">
            {error}
          </p>
        )}
        {!sections && !error && <Spinner label="Загрузка разделов..." className="py-4" />}
        {sections?.map(({ key, label, visible }) => (
          <div key={key} className="flex min-h-10 items-center justify-between gap-3">
            <span className="text-sm">{label}</span>
            <Switch
              checked={visible}
              disabled={saving}
              aria-label={`Показывать раздел «${label}»`}
              onCheckedChange={(on) => void toggle(key, on)}
            />
          </div>
        ))}
      </CardContent>
    </Card>
  )
}
