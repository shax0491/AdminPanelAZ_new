import { useState } from 'react'
import { Copy } from 'lucide-react'
import { Button } from '@/components/ui/button'
import { copyText } from '@/lib/clipboard'

/** Команда установки раздела на сервере (если без неё раздел не работает) с копированием. */
export default function InstallCommand({ command, where }: { command: string; where?: string | null }) {
  const [copied, setCopied] = useState(false)
  const copy = async () => {
    const ok = await copyText(command)
    setCopied(ok)
    if (ok) window.setTimeout(() => setCopied(false), 1500)
  }
  return (
    <div className="mt-2 rounded-md border bg-muted/40 px-2.5 py-2">
      <div className="flex items-center justify-between gap-2">
        <span className="text-xs text-muted-foreground">Установка{where ? ` ${where}` : ''}:</span>
        <Button type="button" variant="ghost" size="sm" className="h-6 gap-1 px-2 text-xs" onClick={() => void copy()}>
          <Copy size={12} aria-hidden />
          {copied ? 'Скопировано' : 'Скопировать'}
        </Button>
      </div>
      <code className="mt-1 block break-all font-mono text-xs">{command}</code>
    </div>
  )
}
