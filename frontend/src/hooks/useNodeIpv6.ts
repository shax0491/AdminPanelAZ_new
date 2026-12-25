import { useEffect, useState } from 'react'
import { getNodesIpv6Summary, type NodeIpv6Summary } from '@/api/ipv6'

// Один запрос на все карточки «Узлов»; кэш 30 с, чтобы не опрашивать агентов при каждом рендере.
let cache: { at: number; data: Promise<Record<string, NodeIpv6Summary>> } | null = null
let version = 0
const listeners = new Set<(version: number) => void>()

/** Dual-Stack узла переключили: все карточки и бейджи перечитывают состояние. */
export function refreshNodesIpv6() {
  cache = null
  version += 1
  listeners.forEach((notify) => notify(version))
}

export function useNodesIpv6Version(): number {
  const [current, setCurrent] = useState(version)
  useEffect(() => {
    listeners.add(setCurrent)
    return () => {
      listeners.delete(setCurrent)
    }
  }, [])
  return current
}

function loadSummary() {
  if (!cache || Date.now() - cache.at > 30_000) {
    cache = { at: Date.now(), data: getNodesIpv6Summary().catch(() => ({})) }
  }
  return cache.data
}

/** Фактическое состояние IPv6 узла: undefined - загружается, null - узла нет в ответе. */
export function useNodeIpv6Summary(nodeId: number | null | undefined): NodeIpv6Summary | null | undefined {
  const current = useNodesIpv6Version()
  const [item, setItem] = useState<NodeIpv6Summary | null | undefined>(undefined)
  useEffect(() => {
    let alive = true
    if (nodeId == null) setItem(null)
    else void loadSummary().then((all) => alive && setItem(all[String(nodeId)] ?? null))
    return () => {
      alive = false
    }
  }, [nodeId, current])
  return item
}
