import { Navigate, Route, Routes } from 'react-router-dom'
import LazyPage from '@/components/LazyPage'
import { lazyWithRetry } from '@/lib/lazyWithRetry'
import FeatureGate from '@/tg-mini/FeatureGate'

// Отдельный ленивый чанк: названия протоколов не должны попадать в код, доступный до входа.
const Awg = lazyWithRetry(() => import('@/tg-mini/pages/Awg'))
const Mtproxy = lazyWithRetry(() => import('@/tg-mini/pages/Mtproxy'))
const Warper = lazyWithRetry(() => import('@/tg-mini/pages/Warper'))

export default function AdminScreens() {
  return (
    <Routes>
      <Route
        path="warper"
        element={
          <FeatureGate featureKey="warper">
            <LazyPage>
              <Warper />
            </LazyPage>
          </FeatureGate>
        }
      />
      <Route
        path="awg"
        element={
          <LazyPage>
            <Awg />
          </LazyPage>
        }
      />
      <Route path="awg2" element={<Navigate to="/awg?v=2" replace />} />
      <Route path="awg3" element={<Navigate to="/awg?v=3" replace />} />
      <Route
        path="mtproxy"
        element={
          <FeatureGate featureKey="mtproxy">
            <LazyPage>
              <Mtproxy />
            </LazyPage>
          </FeatureGate>
        }
      />
      <Route path="*" element={<Navigate to="/" replace />} />
    </Routes>
  )
}
