#!/usr/bin/env bash
# Маршрут /sub/ (подписки): одна строка в работающем сайте, повтор, откат, удаление, шаблоны панели и портала.
# shellcheck disable=SC2034  # переменные читает eval в check()
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT
export ENV_FILE="$TMP/.env"
printf 'DOMAIN=panel.example.com\nBACKEND_PORT=8123\n' >"$ENV_FILE"
export NGINX_SITES_AVAILABLE_DIR="$TMP/nginx/sites-available" NGINX_SITES_ENABLED_DIR="$TMP/nginx/sites-enabled" \
  NGINX_SNIPPETS_DIR="$TMP/nginx/snippets" NGINX_CONF_D_DIR="$TMP/nginx/conf.d" NGINX_BACKUPS_DIR="$TMP/nginx/backups" \
  CLOUDFLARE_PROXY_ENABLED=true
mkdir -p "$NGINX_SITES_AVAILABLE_DIR" "$NGINX_SITES_ENABLED_DIR" "$TMP/bin"
printf '#!/usr/bin/env bash\n[[ ! -e "%s/fail" ]]\n' "$TMP" >"$TMP/bin/nginx"
printf '#!/usr/bin/env bash\necho "$*" >>"%s/systemctl.log"\n' "$TMP" >"$TMP/bin/systemctl"
chmod +x "$TMP/bin/nginx" "$TMP/bin/systemctl"
export PATH="$TMP/bin:$PATH"
# shellcheck source=scripts/nginx-common.sh
source "$ROOT_DIR/scripts/nginx-common.sh"
nginx_common_init

pass=0
fail=0
check() {
  if eval "$2"; then
    pass=$((pass + 1))
    echo "  OK  $1"
  else
    fail=$((fail + 1))
    echo "  FAIL $1" >&2
  fi
}

SITE="$NGINX_SITES_AVAILABLE_DIR/panel"
SNIPPET="$NGINX_SNIPPETS_DIR/adminpanelaz-sub.conf"
INCLUDE='include snippets/adminpanelaz-sub.conf;'
cat >"$SITE" <<'VHOST'
server {
    listen 80;
    server_name panel.example.com;
}
server {
    listen 443 ssl;
    server_name panel.example.com;
    auth_basic "panel";   # пароль владельца
    location / { proxy_pass http://127.0.0.1:8123; }
}
VHOST
cp "$SITE" "$NGINX_SITES_ENABLED_DIR/panel"
rm "$SITE"
SITE="$NGINX_SITES_ENABLED_DIR/panel"
ORIG="$(cat "$SITE")"

echo "[test] nginx -t не прошёл: сайт и файлы как до запуска"
: >"$TMP/fail"
if (nginx_setup_sub_route panel.example.com) >"$TMP/out" 2>&1; then rc=0; else rc=$?; fi
check "код ошибки" '[[ "$rc" -ne 0 ]]'
check "сайт не изменён" '[[ "$(cat "$SITE")" == "$ORIG" ]]'
check "snippet и conf.d убраны" '[[ ! -e "$SNIPPET" && ! -e "$NGINX_CONF_D_DIR/adminpanelaz-privacy-log.conf" ]]'
check "nginx не перезагружался" '[[ ! -e "$TMP/systemctl.log" ]]'
rm "$TMP/fail"

echo "[test] установка в работающий сайт"
OLD_COPY="$NGINX_SITES_AVAILABLE_DIR/panel.bak-20260101-000000"
cp "$SITE" "$OLD_COPY"
(nginx_setup_sub_route panel.example.com) >"$TMP/out" 2>&1
check "include один" '[[ "$(grep -cF "$INCLUDE" "$SITE")" -eq 1 ]]'
check "include в блоке HTTPS" '[[ "$(grep -nF "$INCLUDE" "$SITE" | cut -d: -f1)" -gt "$(grep -n "listen 443" "$SITE" | cut -d: -f1)" ]]'
check "старая копия сайта не тронута" '[[ "$(cat "$OLD_COPY")" == "$ORIG" ]]'
check "остальной сайт прежний" '[[ "$(grep -vF "$INCLUDE" "$SITE" | sed "/^$/d")" == "$ORIG" ]]'
check "порт из .env, без плейсхолдеров" 'grep -qF "127.0.0.1:8123" "$SNIPPET" && ! grep -q "__" "$SNIPPET"'
check "без пароля, с лимитом и без журналов" 'grep -q "auth_basic off;" "$SNIPPET" && grep -q "limit_req zone=adminpanelaz_sub" "$SNIPPET" && grep -q "access_log off;" "$SNIPPET" && grep -q "error_log /dev/null" "$SNIPPET"'
check "зона limit_req в conf.d" 'grep -q "zone=adminpanelaz_sub:" "$NGINX_CONF_D_DIR/adminpanelaz-privacy-log.conf"'
check "nginx перезагружен" 'grep -q "reload nginx" "$TMP/systemctl.log"'

echo "[test] повтор ничего не дублирует, новый порт подхватывается"
printf 'DOMAIN=panel.example.com\nBACKEND_PORT=9000\nCLOUDFLARE_PROXY_ENABLED=false\n' >"$ENV_FILE"
(CLOUDFLARE_PROXY_ENABLED="" nginx_setup_sub_route panel.example.com) >"$TMP/out" 2>&1
check "include по-прежнему один" '[[ "$(grep -cF "$INCLUDE" "$SITE")" -eq 1 ]]'
check "новый порт, без realip Cloudflare" 'grep -qF "127.0.0.1:9000" "$SNIPPET" && ! grep -q "cloudflare-realip" "$SNIPPET"'
check "незнакомый домен — ошибка" '! (nginx_setup_sub_route other.example.com) >/dev/null 2>&1'
check "после ошибки snippet на месте" '[[ -f "$SNIPPET" ]]'

echo "[test] удаление"
(nginx_remove_sub_route) >/dev/null 2>&1
nginx_install_txn_commit
check "include и snippet убраны" '! grep -qF "$INCLUDE" "$SITE" && [[ ! -e "$SNIPPET" ]]'

echo "[test] новые установки получают маршрут сразу"
check "панель на корне" '[[ "$(nginx_panel_location_blocks "" 8000)" == *"$INCLUDE"* ]]'
check "панель в подпути" '[[ "$(nginx_panel_location_blocks /panel 8000)" == *"$INCLUDE"* ]]'
check "портал" '[[ "$(nginx_portal_location_blocks 8000)" == *"$INCLUDE"* ]]'
check "snippet для чужого сайта не дублирует маршрут" '[[ "$(nginx_render_subpath_template /panel 8000)" != *"$INCLUDE"* ]]'

echo "[test] отдельный поддомен: открыт только /sub/, панели нет"
export LETSENCRYPT_DIR="$TMP/le"
SUBSITE="$NGINX_SITES_AVAILABLE_DIR/sub_example_com"
STUB='nginx_obtain_letsencrypt_cert_hosts() { echo "$2" >"$TMP/issued"; }; nginx_install_default_deny() { :; }'
: >"$TMP/fail"
if (eval "$STUB"; nginx_setup_sub_site sub.example.com) >"$TMP/out" 2>&1; then rc=0; else rc=$?; fi
check "nginx -t не прошёл: сайта и snippet нет" '[[ "$rc" -ne 0 && ! -e "$SUBSITE" && ! -L "$NGINX_SITES_ENABLED_DIR/sub_example_com" && ! -e "$SNIPPET" ]]'
rm "$TMP/fail"
(eval "$STUB"; nginx_setup_sub_site sub.example.com) >"$TMP/out" 2>&1
check "сертификат выпущен на поддомен" '[[ "$(cat "$TMP/issued")" == sub.example.com ]] && grep -qF "$TMP/le/live/sub.example.com/fullchain.pem" "$SUBSITE"'
check "в панель ведёт только snippet /sub/" '[[ "$(grep -cF "$INCLUDE" "$SUBSITE")" -eq 1 ]] && ! grep -q "proxy_pass" "$SUBSITE" && [[ "$(grep -c "return 404;" "$SUBSITE")" -eq 2 ]]'
check "без плейсхолдеров и журналов, сайт включён" '! grep -q "__" "$SUBSITE" && [[ "$(grep -c "access_log off;" "$SUBSITE")" -eq 2 && -e "$NGINX_SITES_ENABLED_DIR/sub_example_com" ]]'
(nginx_remove_sub_route) >/dev/null 2>&1
nginx_install_txn_commit
check "--remove удаляет сайт поддомена, сайт панели на месте" '[[ ! -e "$SUBSITE" && ! -L "$NGINX_SITES_ENABLED_DIR/sub_example_com" && -f "$SITE" ]]'

echo "Passed: $pass  Failed: $fail"
[[ "$fail" -eq 0 ]]
