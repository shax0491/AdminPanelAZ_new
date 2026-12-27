// Отдельно от api.ts: пути с названиями протоколов не попадают в код, доступный до входа.
import { tgFetch } from '@/tg-mini/api'
import type { TgMiniAwg2Status, TgMiniMtproxyNode, TgMiniWarperStatus } from '@/types'

export async function getTgWarperStatus(): Promise<TgMiniWarperStatus> {
  return tgFetch<TgMiniWarperStatus>('/warper/status')
}

export async function getTgAwg2Status(): Promise<TgMiniAwg2Status> {
  return tgFetch<TgMiniAwg2Status>('/awg2/status')
}

// /awg3/status отвечает в той же форме, что /awg2/status
export async function getTgAwg3Status(): Promise<TgMiniAwg2Status> {
  return tgFetch<TgMiniAwg2Status>('/awg3/status')
}

export async function getTgMtproxyStatus(): Promise<{ nodes: TgMiniMtproxyNode[] }> {
  return tgFetch<{ nodes: TgMiniMtproxyNode[] }>('/mtproxy/status')
}
