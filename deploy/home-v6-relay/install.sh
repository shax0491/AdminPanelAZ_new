#!/usr/bin/env bash
# Домашний IPv6-ретранслятор для AWG 3: UDP/IPv4 на порту ВМ -> UDP/IPv6 узла (порт AWG 3 узла 51821).
# Запускать на ВМ/сервере дома, у которого есть глобальный IPv6 (Proxmox-ВМ за роутером).
#   bash install.sh de1=2602:fc16:2:6df::ec5a:6106 de2=2a0c:4ac1:4:2aa::a:6206
# Аргумент: <узел>=<IPv6-адрес узла>:<порт на ВМ>. Порт = база реле узла + 6 (AWG 3), как у РУ-реле: DE1 6106, DE2 6206, NL2 6406, DE4 6506...
# Замена адреса при блокировке: поправить TARGET в /etc/awg-v6/<узел>.env и `systemctl restart "awg-v6@<узел>-*"`.
set -euo pipefail
[ "$(id -u)" = 0 ] || { echo "нужен root"; exit 1; }
[ $# -ge 1 ] || { sed -n 2,7p "$0"; exit 1; }
command -v socat >/dev/null || { apt-get update -qq && apt-get install -y -qq socat >/dev/null; }
mkdir -p /etc/awg-v6
cat > /usr/local/bin/awg-v6-run <<'S'
#!/bin/bash
# awg-v6-run <узел>-<порт>: UDP4:<порт> -> IPv6 узла (TARGET в /etc/awg-v6/<узел>.env), порт узла 51821 (AWG 3)
n=$1; node=${n%-*}; port=${n##*-}
. /etc/awg-v6/$node.env
exec /usr/bin/socat -T 300 UDP4-LISTEN:$port,fork,reuseaddr "UDP6:[$TARGET]:51821"
S
chmod +x /usr/local/bin/awg-v6-run
cat > /etc/systemd/system/awg-v6@.service <<'U'
[Unit]
Description=AWG3 UDP4:%i -> IPv6 узла (/etc/awg-v6/<узел>.env, TARGET=IPv6-адрес)
After=network-online.target
[Service]
ExecStart=/usr/local/bin/awg-v6-run %i
Restart=always
# залипший UDP-поток socat перестаёт получать ответы узла; перезапуск каждые 15 мин, WireGuard переподключается сам
RuntimeMaxSec=900
RestartSec=2
[Install]
WantedBy=multi-user.target
U
for a in "$@"; do
  node=${a%%=*}; rest=${a#*=}; port=${rest##*:}; addr=${rest%:*}
  [[ "$node" =~ ^[a-z0-9]+$ && "$port" =~ ^[0-9]+$ && "$addr" == *:* ]] || { echo "неверный аргумент: $a"; exit 1; }
  echo "TARGET=$addr" > "/etc/awg-v6/$node.env"
  systemctl enable --now "awg-v6@$node-$port" >/dev/null 2>&1; systemctl restart "awg-v6@$node-$port"
  echo "$node: UDP $port -> [$addr]:51821  ($(systemctl is-active "awg-v6@$node-$port"))"
done
echo "Дальше: на роутере пробросьте эти UDP-порты на эту ВМ, а в панели (узел -> Адреса подключения) добавьте строку _2=<белый IP дома>:<база реле>, например _2=77.37.174.115:6100"
