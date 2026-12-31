#!/usr/bin/env bash
# Открыть маршрут /sub/ (подписки AZ Client): в работающем сайте панели или портала либо на отдельном поддомене.
# Usage: sudo ./scripts/nginx-setup-sub.sh [домен] [--remove]
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
ENV_FILE="${ENV_FILE:-$ROOT_DIR/backend/.env}"

# shellcheck source=scripts/nginx-common.sh
source "$ROOT_DIR/scripts/nginx-common.sh"
nginx_common_init

usage() {
  cat <<'USAGE'
Использование: sudo ./scripts/nginx-setup-sub.sh [домен] [--remove] [--help]

Открывает маршрут /sub/ для подписок AZ Client: без пароля самой панели, с ограничением
частоты запросов и без записи ссылок в журналы.
  - Домен панели, портала или другой сайт на этом сервере: добавляется одна строка include.
  - Новый поддомен (sub.example.com): выпускается сертификат Let's Encrypt и создаётся
    отдельный сайт, где открыт только /sub/, а панель недоступна (404). Нужна A-запись
    поддомена на этот сервер и открытый порт 80.
Если nginx -t не проходит, всё возвращается как было. Повторный запуск безопасен.

  домен      Адрес из «Настройки → Подписки»; по умолчанию PORTAL_DOMAIN, затем DOMAIN из backend/.env
  --remove   Убрать маршрут /sub/ со всех сайтов и удалить отдельный сайт подписок

Переменные: EMAIL (для Let's Encrypt), SSL_CERT и SSL_KEY (свой сертификат для поддомена).
USAGE
}

domain=""
remove=false
for arg in "$@"; do
  case "$arg" in
    --help | -h) usage; exit 0 ;;
    --remove) remove=true ;;
    -*) usage >&2; exit 2 ;;
    *) domain="$arg" ;;
  esac
done

nginx_require_root
command -v nginx >/dev/null 2>&1 || nginx_die "nginx не установлен: панель открыта напрямую, маршрут /sub/ в ней уже есть"

if [[ "$remove" == true ]]; then
  nginx_remove_sub_route
  nginx -t || nginx_install_txn_abort "nginx -t не прошёл"
  nginx_install_txn_commit
  systemctl reload nginx || nginx_die "Не удалось перезагрузить nginx"
  nginx_log "Маршрут /sub/ убран"
  exit 0
fi

domain="$(nginx_normalize_host "${domain:-$(nginx_env_get PORTAL_DOMAIN)}")"
[[ -n "$domain" ]] || domain="$(nginx_normalize_host "$(nginx_env_get DOMAIN)")"
[[ -n "$domain" ]] || nginx_die "Укажите домен: sudo ./scripts/nginx-setup-sub.sh sub.example.com"
nginx_is_safe_host "$domain" || nginx_die "Недопустимый домен"

known=false
for key in DOMAIN PORTAL_DOMAIN; do
  [[ "$domain" != "$(nginx_normalize_host "$(nginx_env_get "$key")")" ]] || known=true
done
if [[ "$known" == true || -n "$(nginx_list_vhosts_for_domain "$domain")" ]]; then
  nginx_setup_sub_route "$domain"
else
  nginx_setup_sub_site "$domain"
fi
nginx_log "Готово: https://${domain}/sub/ открыт для подписок"
nginx_log "Если это отдельный поддомен, укажите https://${domain} в поле «Публичный адрес»"
nginx_log "Вернитесь в «Настройки → Подписки» и нажмите «Проверить»"
