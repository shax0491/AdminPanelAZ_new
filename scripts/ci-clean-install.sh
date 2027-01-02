#!/usr/bin/env bash
# Чистая установка на пустой Ubuntu (только для CI): панель, пустая база, маршрут /sub/, перезапуск.
# Ставит службы и nginx в систему, поэтому вне CI не запускается.
set -euo pipefail

[[ "${CI:-}" == true && "$(id -u)" == 0 ]] || { echo "только для CI, от root" >&2; exit 2; }
cd "$(dirname "${BASH_SOURCE[0]}")/.."

fail() {
  echo "::error::$*"
  journalctl -u adminpanelaz --no-pager -n 80 || true
  journalctl -u nginx --no-pager -n 20 || true
  ss -ltnp || true
  exit 1
}

wait_ready() {
  for _ in $(seq 60); do
    curl -fsSk -o /dev/null "$1" 2>/dev/null && return 0
    sleep 1
  done
  fail "панель не ответила: $1"
}

bash install.sh --non-interactive --with-systemd -y | sed "/Пароль:/d" || fail "install.sh завершился ошибкой"
port="$(sed -n 's/^BACKEND_PORT=//p' backend/.env)"
base="http://127.0.0.1:${port:-8000}"
wait_ready "$base/api/health"

# подписка с режимом «только RU-прокси» на новой базе: таблицы и столбцы на месте, ответ по ссылке верный
token="$(cd backend && .venv/bin/python - <<'PY' | tail -n 1
from app.database import SessionLocal
from app.services import subscriptions as service
from app.services.feature_guards import get_feature_service

get_feature_service().update_toggles({"subscriptions": True})
with SessionLocal() as db:
    sub = service.save_subscription(db, None, {"name": "CI", "address_mode": "relay"})
    db.commit()
    print(service.decrypt_secret(sub.token_encrypted, service.get_settings().secret_key))
PY
)"
systemctl restart adminpanelaz
wait_ready "$base/api/health"
curl -fsS "$base/sub/$token" | grep -q '"format": *"az-subscription"' || fail "/sub/ не отдал подписку"

# отдельный сайт подписок: открыт только /sub/
systemctl disable --now apache2 >/dev/null 2>&1 || true # в образе GitHub может занимать порт 80
apt-get install -y -qq nginx >/dev/null
openssl req -x509 -newkey rsa:2048 -nodes -days 2 -subj /CN=sub.example.com -keyout /tmp/sub.key -out /tmp/sub.crt 2>/dev/null
SSL_CERT=/tmp/sub.crt SSL_KEY=/tmp/sub.key ./scripts/nginx-setup-sub.sh sub.example.com || fail "nginx-setup-sub.sh"
code() { curl -sk -o /dev/null -w '%{http_code}' --resolve sub.example.com:443:127.0.0.1 "https://sub.example.com$1"; }
[[ "$(code "/sub/$token")" == 200 ]] || fail "подписка через nginx: $(code "/sub/$token")"
[[ "$(code /)$(code /login)$(code /sub/wrong)" == 404404404 ]] || fail "на адресе подписок открыто лишнее"
systemctl stop nginx
./scripts/nginx-setup-sub.sh --remove || fail "nginx-setup-sub.sh --remove"

# открытая вкладка (поток событий) не должна держать остановку до SIGKILL
start=$SECONDS
systemctl restart adminpanelaz
((SECONDS - start < 20)) || fail "перезапуск занял $((SECONDS - start)) с"
wait_ready "$base/api/health"
if journalctl -u adminpanelaz --no-pager | grep -E 'Traceback|SAWarning|result .timeout'; then
  fail "в журнале панели ошибки"
fi
echo "Чистая установка: ок"
