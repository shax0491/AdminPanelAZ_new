#!/usr/bin/env bash
# Ещё один proxy_agent на том же хосте: для общего RU-реле, где каждый узел VPN - отдельная карточка в панели.
# Использование: sudo ./scripts/proxy-agent-add-instance.sh <порт-агента> <IPv4-узла>
# Агент видит в nat только правила с этим IPv4 (PROXY_AGENT_ONLY_DEST), ключ и прочие настройки берутся
# из основного backend/proxy_agent.env. Правила DNAT/SNAT под каждый узел создаёт админ (proxy.sh-стиль).
set -euo pipefail

PORT="${1:?порт агента, например 9102}"
DEST="${2:?IPv4 узла, например 203.0.113.10}"
BASE="${3:-}" # начало сотни портов реле (6100, 6200, …), если реле даёт узлу свои порты
[[ "$PORT" =~ ^[0-9]+$ ]] && (( PORT >= 1024 && PORT <= 65535 )) || { echo "Недопустимый порт: $PORT" >&2; exit 1; }
[[ "$DEST" =~ ^([0-9]{1,3}\.){3}[0-9]{1,3}$ ]] || { echo "Недопустимый IPv4: $DEST" >&2; exit 1; }

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
BASE_ENV="$ROOT_DIR/backend/proxy_agent.env"
BASE_UNIT="${SYSTEMD_UNIT_DIR:-/etc/systemd/system}/adminpanelaz-proxy.service"
NEW_ENV="$ROOT_DIR/backend/proxy_agent_${PORT}.env"
NEW_UNIT="${SYSTEMD_UNIT_DIR:-/etc/systemd/system}/adminpanelaz-proxy-${PORT}.service"
STATE_DIR="/var/lib/adminpanelaz-proxy-${PORT}"

[[ -f "$BASE_ENV" ]] || { echo "Нет $BASE_ENV: сначала установите основной агент (docs/proxy-agent.md)" >&2; exit 1; }
[[ -f "$BASE_UNIT" ]] || { echo "Нет $BASE_UNIT: сначала scripts/install-proxy-systemd.sh" >&2; exit 1; }

install -m 600 "$BASE_ENV" "$NEW_ENV"
sed -i -E '/^PROXY_AGENT_(PORT|STATE_DIR|ONLY_DEST|RELAY_PORT_BASE)=/d' "$NEW_ENV"
printf 'PROXY_AGENT_PORT=%s\nPROXY_AGENT_STATE_DIR=%s\nPROXY_AGENT_ONLY_DEST=%s\n' "$PORT" "$STATE_DIR" "$DEST" >> "$NEW_ENV"
[[ -z "$BASE" ]] || printf 'PROXY_AGENT_RELAY_PORT_BASE=%s\n' "$BASE" >> "$NEW_ENV"
mkdir -p "$STATE_DIR/logs" "$STATE_DIR/run"

sed -e "s|proxy_agent.env|proxy_agent_${PORT}.env|" \
    -e "s|^Environment=PROXY_AGENT_STATE_DIR=.*|Environment=PROXY_AGENT_STATE_DIR=${STATE_DIR}|" \
    "$BASE_UNIT" > "$NEW_UNIT"

systemctl daemon-reload
systemctl enable --now "adminpanelaz-proxy-${PORT}.service"
echo "Готово: агент на порту ${PORT} отвечает за узел ${DEST}. Откройте порт ${PORT} для IP панели и добавьте карточку (host:${PORT})."
