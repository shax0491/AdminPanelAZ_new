import { apiFetch } from './http'

export interface MiniSection {
  /** Он же адрес раздела в Mini App. */
  key: string
  label: string
  visible: boolean
}

export const getMiniSections = () => apiFetch<{ sections: MiniSection[] }>('/settings/telegram/mini-sections')
export const saveMiniSections = (hidden: string[]) =>
  apiFetch<{ sections: MiniSection[] }>('/settings/telegram/mini-sections', {
    method: 'PUT',
    body: JSON.stringify({ hidden }),
  })
