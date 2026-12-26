import { useFeatureModules } from '@/context/FeatureModulesContext'

// Порты подключения по каждому адресу входа узла. Та же арифметика, что в backend/app/services/wireguard_endpoint.py:
// у РУ-реле («host:6201») порт = база (6200) + индекс протокола, у прямого адреса порты узла как есть.
const PROTOCOLS: ReadonlyArray<{ label: string; native: number; features: string[] }> = [
  { label: 'OpenVPN vpn', native: 50080, features: ['openvpn'] },
  { label: 'OpenVPN AZ', native: 50443, features: ['openvpn'] },
  { label: 'WireGuard vpn', native: 51080, features: ['wireguard', 'amneziawg'] },
  { label: 'WireGuard AZ', native: 51443, features: ['wireguard', 'amneziawg'] },
  { label: 'AWG 2.0 vpn', native: 53080, features: ['awg2'] },
  { label: 'AWG 2.0 AZ', native: 53443, features: ['awg2'] },
  { label: 'AWG 1.5 / AWG 3', native: 51821, features: ['amneziawg', 'awg3'] },
]

export function entryPorts(hostLine: string): { host: string; relay: boolean; ports: Array<{ label: string; port: string }> } {
  const value = hostLine.trim()
  const i = value.lastIndexOf(':')
  const tail = i > 0 ? value.slice(i + 1) : ''
  const relay = /^\d+$/.test(tail) && value.indexOf(':') === i
  const base = relay ? Math.floor(Number(tail) / 100) * 100 : 0
  return {
    host: relay ? value.slice(0, i) : value,
    relay,
    ports: PROTOCOLS.map((p, idx) => ({
      label: p.label,
      port: relay ? String(base + idx) : idx === PROTOCOLS.length - 1 ? '51821 (AWG 3: 51900-51999)' : String(p.native),
    })),
  }
}

export default function EntryPortsHint({ hosts, selected }: { hosts: string[]; selected?: string }) {
  const { isEnabled } = useFeatureModules()
  const list = hosts.map((h) => h.trim()).filter(Boolean)
  if (list.length === 0) return null
  const sel = (selected || list[0]).trim()
  const infos = list.map((h) => ({ line: h, info: entryPorts(h) }))
  return (
    <div className="overflow-x-auto rounded-md border border-border/60 bg-muted/30 px-3 py-2 text-xs text-muted-foreground">
      <div className="mb-1 font-medium text-foreground">Порты по адресам входа (выбранный подсвечен)</div>
      <table className="w-full border-collapse">
        <thead>
          <tr>
            <th className="py-0.5 pr-3 text-left font-normal" />
            {infos.map(({ line, info }) => (
              <th key={line} className={'px-2 py-0.5 text-left font-medium ' + (line === sel ? 'text-foreground' : '')} title={line}>
                {info.host}
                <div className="font-normal">{info.relay ? 'реле' : 'прямое'}</div>
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {PROTOCOLS.map((p, idx) => p.features.some(isEnabled) && (
            <tr key={p.label}>
              <td className="py-0.5 pr-3">{p.native === 51821 && !isEnabled('amneziawg') ? 'AWG 3' : p.label}</td>
              {infos.map(({ line, info }) => (
                <td key={line} className={'px-2 py-0.5 font-mono ' + (line === sel ? 'text-foreground' : '')}>
                  {info.ports[idx].port}
                </td>
              ))}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  )
}
