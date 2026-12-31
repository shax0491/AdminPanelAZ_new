import { useEffect, useState } from 'react'
import {
  Cloud,
  Database,
  FileKey,
  KeyRound,
  LayoutDashboard,
  MessageSquare,
  Send,
  Server,
  MessagesSquare,
  Rss,
  Settings,
  Shield,
  Users,
} from 'lucide-react'
import type { LucideIcon } from 'lucide-react'
import { NavLink, useLocation } from 'react-router-dom'
import { cn } from '@/lib/utils'
import { getRequestsCount } from '@/api/users'
import { getTgMeMessagesUnread, getTgMessagesUnreadTotal } from '@/tg-mini/api'
import { useIntervalWhenVisible } from '@/hooks/useIntervalWhenVisible'

interface MiniTabItem {
  to: string
  label: string
  shortLabel?: string
  icon: LucideIcon
  end?: boolean
  featureKey?: string
  /** Shown when any of these features is on. */
  anyFeatureKeys?: string[]
  badge?: number
  badgeLabel?: string
}

function userTabs(unreadMessages: number): MiniTabItem[] {
  return [
    { to: '/', label: 'Конфиги', icon: FileKey, end: true },
    {
      to: '/messages',
      label: 'Чат',
      icon: MessagesSquare,
      badge: unreadMessages,
      badgeLabel: 'непрочитанных',
      featureKey: 'user_messaging',
    },
    { to: '/settings', label: 'Настройки', icon: Settings },
  ]
}

function adminTabs(pendingRequests: number, unreadMessages: number): MiniTabItem[] {
  return [
    { to: '/', label: 'Дашборд', shortLabel: 'Сводка', icon: LayoutDashboard, end: true },
    { to: '/configs', label: 'Конфиги', icon: FileKey },
    { to: '/subscriptions', label: 'Подписки', icon: Rss, featureKey: 'subscriptions' },
    { to: '/clients', label: 'Клиенты', icon: Users },
    {
      to: '/requests',
      label: 'Заявки',
      shortLabel: 'Заявки',
      icon: MessageSquare,
      badge: pendingRequests,
    },
    {
      to: '/messages',
      label: 'Чат',
      shortLabel: 'Чат',
      icon: MessagesSquare,
      badge: unreadMessages,
      badgeLabel: 'непрочитанных',
      featureKey: 'user_messaging',
    },
    { to: '/nodes', label: 'Узлы', icon: Server },
    { to: '/warper', label: 'WARP', icon: Cloud, featureKey: 'warper' },
    { to: '/awg', label: 'AmneziaWG', shortLabel: 'AWG', icon: Shield, anyFeatureKeys: ['awg2', 'awg3'] },
    { to: '/mtproxy', label: 'MTProxy', shortLabel: 'MTP', icon: Send, featureKey: 'mtproxy' },
    { to: '/unlock-codes', label: 'Unlock-ключи', shortLabel: 'Ключи', icon: KeyRound, featureKey: 'unlock_codes' },
    { to: '/cidr', label: 'CIDR', icon: Database },
    { to: '/settings', label: 'Настройки', shortLabel: 'Настр.', icon: Settings },
  ]
}

function hapticSelect() {
  window.Telegram?.WebApp.HapticFeedback?.selectionChanged?.()
}

interface MiniBottomNavProps {
  isAdmin: boolean
  features?: Record<string, boolean>
  /** Разделы, скрытые в настройках: адреса без косой черты. */
  hidden?: string[]
}

function miniTabsForRole(
  isAdmin: boolean,
  pendingRequests: number,
  unreadMessages: number,
  features?: Record<string, boolean>,
  hidden: string[] = [],
): MiniTabItem[] {
  const tabs = isAdmin
    ? adminTabs(pendingRequests, unreadMessages)
    : userTabs(unreadMessages)
  return tabs.filter((tab) => {
    if (hidden.includes(tab.to.slice(1))) return false
    if (tab.anyFeatureKeys) return tab.anyFeatureKeys.some((key) => Boolean(features?.[key]))
    if (!tab.featureKey) return true
    return Boolean(features?.[tab.featureKey])
  })
}

export default function MiniBottomNav({ isAdmin, features, hidden = [] }: MiniBottomNavProps) {
  const [pendingRequests, setPendingRequests] = useState(0)
  const [unreadMessages, setUnreadMessages] = useState(0)
  const { pathname } = useLocation()
  const chatEnabled = Boolean(features?.user_messaging) && !hidden.includes('messages')

  // restartKey: после одобрения заявки счётчик не должен ждать следующего
  // опроса — смена экрана обновляет бейдж сразу (Fider #46).
  const loadPending = () => {
    void getRequestsCount('pending')
      .then((count) => setPendingRequests(count))
      .catch(() => {})
  }
  useIntervalWhenVisible(loadPending, 60_000, {
    enabled: isAdmin && !hidden.includes('requests'),
    runOnMount: true,
    onBecomeVisible: loadPending,
    restartKey: pathname,
  })

  useEffect(() => {
    if (!chatEnabled) setUnreadMessages(0)
  }, [chatEnabled])

  const loadUnread = () => {
    const request = isAdmin ? getTgMessagesUnreadTotal() : getTgMeMessagesUnread()
    void request
      .then((data) => setUnreadMessages(data.count))
      .catch(() => {})
  }
  useIntervalWhenVisible(loadUnread, 30_000, {
    enabled: chatEnabled,
    runOnMount: true,
    onBecomeVisible: loadUnread,
    restartKey: pathname,
  })

  const tabs = miniTabsForRole(isAdmin, pendingRequests, unreadMessages, features, hidden)
  const compact = tabs.length > 3

  return (
    <nav className={cn('tg-mini-tabs', compact && 'is-compact')} aria-label="Навигация мини-приложения">
      {tabs.map((tab) => {
        const Icon = tab.icon
        const caption = compact && tab.shortLabel ? tab.shortLabel : tab.label
        return (
          <NavLink
            key={tab.to}
            to={tab.to}
            end={tab.end}
            title={tab.label}
            aria-label={tab.label}
            onClick={hapticSelect}
            className={({ isActive }) => cn('tg-mini-tab', isActive && 'is-active')}
          >
            <span className="tg-mini-tab-icon-wrap">
              <Icon size={compact ? 20 : 22} className="tg-mini-tab-icon" aria-hidden />
              {tab.badge != null && tab.badge > 0 && (
                <span className="tg-mini-tab-badge" aria-label={`${tab.badge} ${tab.badgeLabel ?? 'ожидает'}`}>
                  {tab.badge > 99 ? '99+' : tab.badge}
                </span>
              )}
            </span>
            <span className="tg-mini-tab-label">{caption}</span>
          </NavLink>
        )
      })}
    </nav>
  )
}
