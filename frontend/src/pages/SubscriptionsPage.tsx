import { Link } from 'react-router-dom'
import SubscriptionsView from '@/components/subscriptions/SubscriptionsView'
import { useNotifications } from '@/context/NotificationContext'

export default function SubscriptionsPage() {
  const { success, error } = useNotifications()
  return (
    <SubscriptionsView
      success={success}
      notifyError={error}
      settingsLink={
        <Link className="underline" to="/settings/subscriptions">
          настройках
        </Link>
      }
    />
  )
}
