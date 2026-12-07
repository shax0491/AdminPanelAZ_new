import { useEffect, useState } from 'react'
import { getEntryHosts } from '@/api/configs'

// Две строки списка remote — стандартные (домен и IP узла): выбирать не из чего. Выбор появляется, когда строк больше двух.
export const ENTRY_HOST_CHOICE_MIN = 3

export function useEntryHosts(): string[] {
  const [hosts, setHosts] = useState<string[]>([])
  useEffect(() => {
    getEntryHosts().then(setHosts).catch(() => setHosts([]))
  }, [])
  return hosts
}
