import { useFeatureModules } from '@/context/FeatureModulesContext'

/** «Настройки → Режим IPv6 (Dual-Stack)»; пока модули не загружены - выключен. */
export function useIpv6Mode(): boolean {
  return useFeatureModules().features.ipv6_ui === true
}

/** Показывать ли IPv6: режим включён в настройках или Dual-Stack узла реально работает (живой IPv6 не прячем). */
export function useIpv6Visible(nodeEnabled?: boolean | null): boolean {
  return useIpv6Mode() || nodeEnabled === true
}
