import { useEffect, useRef } from 'react'
import { HashRouter, Route, Routes, useNavigate } from 'react-router-dom'
import LazyPage from '@/components/LazyPage'
import { lazyWithRetry } from '@/lib/lazyWithRetry'
import AdminGate from '@/tg-mini/AdminGate'
import FeatureGate from '@/tg-mini/FeatureGate'
import { TgAuthProvider, useTgAuth } from '@/tg-mini/context/TgAuthContext'
import MiniShell from '@/tg-mini/layout/MiniShell'

// Only the shell and navigation belong to the entry bundle: an anonymous visitor downloads it
// before Telegram sign-in, so it must stay neutral (scripts/check-entry-chunks.mjs --mini-app).
// Every screen, including the configs one, is a lazy chunk served only after sign-in
// (backend/app/routers/tg_mini/static.py).
const Configs = lazyWithRetry(() => import('@/tg-mini/pages/Configs'))
const AdminScreens = lazyWithRetry(() => import('@/tg-mini/AdminScreens'))
const AccessRequests = lazyWithRetry(() => import('@/tg-mini/pages/AccessRequests'))
const Cidr = lazyWithRetry(() => import('@/tg-mini/pages/Cidr'))
const Dashboard = lazyWithRetry(() => import('@/tg-mini/pages/Dashboard'))
const Nodes = lazyWithRetry(() => import('@/tg-mini/pages/Nodes'))
const Clients = lazyWithRetry(() => import('@/tg-mini/pages/Clients'))
const Messages = lazyWithRetry(() => import('@/tg-mini/pages/Messages'))
const Settings = lazyWithRetry(() => import('@/tg-mini/pages/Settings'))
const Subscriptions = lazyWithRetry(() => import('@/tg-mini/pages/Subscriptions'))
const UnlockCodes = lazyWithRetry(() => import('@/tg-mini/pages/UnlockCodes'))

function HomeRoute() {
  const { isAdmin } = useTgAuth()
  return <LazyPage>{isAdmin ? <Dashboard /> : <Configs />}</LazyPage>
}

function StartParamRedirect() {
  const { status } = useTgAuth()
  const navigate = useNavigate()
  const handledRef = useRef(false)

  useEffect(() => {
    if (status !== 'authenticated' || handledRef.current) return

    handledRef.current = true
    const startParam = window.Telegram?.WebApp?.initDataUnsafe?.start_param
    if (typeof startParam !== 'string' || !startParam) return
    void import('@/tg-mini/lib/startParam')
      .then(({ mapTelegramStartParam }) => {
        const target = mapTelegramStartParam(startParam)
        if (target) navigate(target, { replace: true })
      })
      .catch(() => {})
  }, [navigate, status])

  return null
}

export default function TgMiniApp() {
  return (
    <TgAuthProvider>
      <HashRouter>
        <StartParamRedirect />
        <Routes>
          <Route element={<MiniShell />}>
            <Route index element={<HomeRoute />} />
            <Route
              path="configs"
              element={
                <LazyPage>
                  <Configs />
                </LazyPage>
              }
            />
            <Route
              path="clients"
              element={
                <AdminGate>
                  <LazyPage>
                    <Clients />
                  </LazyPage>
                </AdminGate>
              }
            />
            <Route
              path="requests"
              element={
                <AdminGate>
                  <LazyPage>
                    <AccessRequests />
                  </LazyPage>
                </AdminGate>
              }
            />
            <Route
              path="messages"
              element={
                <FeatureGate featureKey="user_messaging">
                  <LazyPage>
                    <Messages />
                  </LazyPage>
                </FeatureGate>
              }
            />
            <Route
              path="unlock-codes"
              element={
                <FeatureGate featureKey="unlock_codes">
                  <AdminGate>
                    <LazyPage>
                      <UnlockCodes />
                    </LazyPage>
                  </AdminGate>
                </FeatureGate>
              }
            />
            <Route
              path="subscriptions"
              element={
                <FeatureGate featureKey="subscriptions">
                  <AdminGate>
                    <LazyPage>
                      <Subscriptions />
                    </LazyPage>
                  </AdminGate>
                </FeatureGate>
              }
            />
            <Route
              path="nodes"
              element={
                <AdminGate>
                  <LazyPage>
                    <Nodes />
                  </LazyPage>
                </AdminGate>
              }
            />
            <Route
              path="cidr"
              element={
                <AdminGate>
                  <LazyPage>
                    <Cidr />
                  </LazyPage>
                </AdminGate>
              }
            />
            <Route
              path="settings"
              element={
                <LazyPage>
                  <Settings />
                </LazyPage>
              }
            />
            <Route
              path="*"
              element={
                <AdminGate>
                  <LazyPage>
                    <AdminScreens />
                  </LazyPage>
                </AdminGate>
              }
            />
          </Route>
        </Routes>
      </HashRouter>
    </TgAuthProvider>
  )
}
