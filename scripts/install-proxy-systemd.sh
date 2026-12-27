#!/usr/bin/env bash
# Служебный скрипт: установка systemd unit для proxy_agent на RU-хосте.
# proxy.sh ставит админ вручную; этот скрипт только агент панели.
set -euo pipefail

if [[ "${INSTALL_FROM_INSTALL_SH:-}" != "1" ]]; then
  echo "[install-proxy-systemd] Установка proxy_agent (systemd). proxy.sh этим скриптом не ставится." >&2
fi

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
SERVICE_NAME="adminpanelaz-proxy"
UNIT_SRC="$ROOT_DIR/systemd/${SERVICE_NAME}.service"
UNIT_DST="${SYSTEMD_UNIT_DIR:-/etc/systemd/system}/${SERVICE_NAME}.service"
ENV_FILE="$ROOT_DIR/backend/proxy_agent.env"
STATE_DIR="${PROXY_AGENT_STATE_DIR:-/var/lib/adminpanelaz-proxy}"
INSTALL_USER="${INSTALL_USER:-root}"
INSTALL_GROUP="${INSTALL_GROUP:-$(id -gn "$INSTALL_USER" 2>/dev/null || echo root)}"

log() {
  echo "[install-proxy-systemd] $*"
}

UNIT_ROOT="${ADMINPANELAZ_UNIT_ROOT:-$ROOT_DIR}"

# shellcheck source=scripts/systemd-unit-lib.sh
source "$ROOT_DIR/scripts/systemd-unit-lib.sh"

render_unit() {
  local port
  port="$(systemd_unit_escape "${PROXY_AGENT_PORT:-9101}")" || return 1
  systemd_unit_render "$UNIT_SRC" /var/lib/adminpanelaz-proxy "$STATE_DIR" \
    "s|Environment=PROXY_AGENT_PORT=9101|Environment=PROXY_AGENT_PORT=${port}|"
}

# Unit на пробу (предпросмотр полного обновления): только stdout, без root и записей.
if [[ "${UNIT_RENDER_ONLY:-}" == 1 ]]; then
  render_unit
  exit 0
fi

if [[ "$(id -u)" -ne 0 ]]; then
  echo "Запустите от root: sudo $0"
  exit 1
fi

if [[ ! -f "$UNIT_SRC" ]]; then
  echo "Нет unit-шаблона: $UNIT_SRC"
  exit 1
fi

chmod +x "$ROOT_DIR/scripts/systemd-exec-proxy.sh" 2>/dev/null || true

mkdir -p "$STATE_DIR/logs" "$STATE_DIR/run"
chown -R "$INSTALL_USER:$INSTALL_GROUP" "$STATE_DIR"

# shellcheck source=lib-agent-key.sh
source "$ROOT_DIR/scripts/lib-agent-key.sh"
persist_agent_api_key "$ENV_FILE" PROXY_AGENT_API_KEY "${PROXY_AGENT_API_KEY:-}"

log "Установка $UNIT_DST"
render_unit >"$UNIT_DST"

# PROXY_AGENT_PORT/PROXY_AGENT_API_KEY идут ТОЛЬКО в proxy_agent.env (EnvironmentFile),
# никогда как Environment= в юните — иначе systemd применит их после EnvironmentFile
# и любая последующая правка .env-файла (например ротация ключа) молча проигнорируется.
PROXY_ENV_FILE="$ROOT_DIR/backend/proxy_agent.env"
_set_env_kv() {
  local file="$1" key="$2" value="$3"
  touch "$file"
  if grep -q "^${key}=" "$file" 2>/dev/null; then
    sed -i "s|^${key}=.*|${key}=${value}|" "$file"
  else
    echo "${key}=${value}" >>"$file"
  fi
}
_set_env_kv "$PROXY_ENV_FILE" PROXY_AGENT_PORT "${PROXY_AGENT_PORT:-9101}"
chmod 600 "$PROXY_ENV_FILE"
chown "$INSTALL_USER:$INSTALL_GROUP" "$PROXY_ENV_FILE"

if ! command -v netfilter-persistent >/dev/null 2>&1; then
  log "Установка iptables-persistent (нужен для сохранения DNAT-правил фронта после ребута)..."
  DEBIAN_FRONTEND=noninteractive apt-get install -y -qq iptables-persistent >/dev/null 2>&1 || \
    log "ВНИМАНИЕ: не удалось поставить iptables-persistent автоматически — поставьте вручную, иначе правила DNAT фронта пропадут после ребута."
fi

systemctl daemon-reload
systemctl enable "$SERVICE_NAME"

log "Установлен и включён $SERVICE_NAME"
log "EnvironmentFile: $ROOT_DIR/backend/proxy_agent.env"
log "Порт по умолчанию: ${PROXY_AGENT_PORT:-9101}"
log "Старт:   systemctl start $SERVICE_NAME"
log "Статус:  systemctl status $SERVICE_NAME"
log "Журнал:  journalctl -u $SERVICE_NAME -f"
log "Файлы:   $STATE_DIR/logs/"
