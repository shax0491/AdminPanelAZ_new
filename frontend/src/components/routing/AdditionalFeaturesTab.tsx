import { Copy } from 'lucide-react'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card'
import { useIpv6Mode } from '@/hooks/useIpv6Ui'

interface Feature {
  title: string
  ipv6?: boolean
  what: string
  where: string
  command: string
}

// Дополнительные возможности: установщик их не спрашивает, включаются здесь или командой на узле.
const FEATURES: Feature[] = [
  {
    title: 'IPv6 Dual-Stack',
    ipv6: true,
    what: 'Клиенты получают IPv4 и IPv6. Нужен рабочий нативный IPv6 на узле (проверка: curl -6 https://ifconfig.co).',
    where: 'Параметры setup → ENABLE_IPV6, IPV6_MODE, IPV6_PROFILE_*; узел → Dual-Stack',
    command: 'cd az-guard && ./az-guard-install.sh --dualstack y',
  },
  {
    title: 'Egress-Guard',
    what: 'Защита от утечек мимо Proton/WARP и автопереключение выхода. Правила ставятся с автооткатом через 300 с.',
    where: 'Узлы → узел → Egress (статус и переключение)',
    command: 'cd az-guard && ./az-guard-install.sh --guard y',
  },
  {
    title: 'Reverse-Tunnel',
    what: 'Обратный туннель relay ↔ exit: выходной узел сам подключается к входному, входящие на него не нужны.',
    where: 'Узлы → узел → Reverse-Tunnel (создать и включить)',
    command: 'cd az-guard && ./az-guard-install.sh --reverse y',
  },
  {
    title: 'Сторож Proton (proton-pick)',
    what: 'Держит Proton-туннели на рабочем сервере с нужной страной выхода и скоростью; меняет ключ, если туннель умер.',
    where: 'Параметры setup → Proton / WARP',
    command: 'python3 /root/antizapret/proton-pick.py --status',
  },
  {
    title: 'Свои домены узлов',
    what: 'Имена ваших узлов, которым клиенты получают настоящие A и AAAA (иначе AAAA режется для IPv4-клиентов).',
    where: 'Редактор файлов → config/own-domains.txt',
    command: 'echo example.org >> /root/antizapret/config/own-domains.txt && systemctl restart kresd@1 kresd@2',
  },
  {
    title: 'Прямой выход с IP узла',
    what: 'Домены идут через AntiZapret, но выходят в интернет с родного IP узла, мимо Proton/WARP.',
    where: 'Редактор файлов → config/include-direct-hosts.txt',
    command: 'nano /root/antizapret/config/include-direct-hosts.txt && /root/antizapret/doall.sh',
  },
  {
    title: 'Свой адрес входа клиента',
    what: 'Клиент подключается к узлу через указанный домен или IP (в том числе через реле); пусто — стандартные адреса узла.',
    where: 'Карточка клиента → «Адрес входа» (также при создании клиента)',
    command: 'в панели; для реле на отдельной машине: curl -fsSL https://raw.githubusercontent.com/shax0491/AntiZapret-VPN_new/main/proxy.sh | bash',
  },
]

export default function AdditionalFeaturesTab() {
  const ipv6Mode = useIpv6Mode()
  return (
    <div className="space-y-3">
      <p className="text-sm text-muted-foreground">
        Эти возможности не спрашиваются при установке (по умолчанию выключены). Включайте нужные в указанном разделе панели или командой на узле.
      </p>
      {FEATURES.filter((f) => ipv6Mode || !f.ipv6).map((f) => (
        <Card key={f.title}>
          <CardHeader className="pb-2">
            <CardTitle className="flex items-center gap-2 text-base">
              {f.title}
              <Badge variant="outline" className="text-[10px] font-normal">дополнительно</Badge>
            </CardTitle>
            <CardDescription>{f.what}</CardDescription>
          </CardHeader>
          <CardContent className="space-y-2 text-sm">
            <div>
              <span className="text-muted-foreground">Где в панели: </span>
              {f.where}
            </div>
            <div className="flex items-start gap-2">
              <code className="min-w-0 flex-1 break-all rounded bg-muted px-2 py-1 text-xs">{f.command}</code>
              <Button
                type="button"
                variant="outline"
                size="sm"
                className="shrink-0"
                onClick={() => void navigator.clipboard?.writeText(f.command)}
                aria-label="Копировать команду"
              >
                <Copy size={14} />
              </Button>
            </div>
          </CardContent>
        </Card>
      ))}
    </div>
  )
}
