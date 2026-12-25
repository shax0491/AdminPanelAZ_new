# Установка proxy_agent (прокси-узел)

Агент панели на **RU VPS** слушает порт **9101** (health / статус / DESTINATION / mappings). Это **не** `node_agent` VPN-узла (`:9100`).

Панель **никогда** не устанавливает и не запускает `proxy.sh`. Сначала на сервере должны появиться правила проброса, потом ставится агент. Правила могут быть двух видов:

- поставлены `proxy.sh` по [инструкции AntiZapret](https://github.com/shax0491/AntiZapret-VPN_new#настроить-прокси-сервер) (iptables);
- написаны вами в `/etc/nftables.conf` — тогда `proxy.sh` не нужен, см. [Реле на nftables](#реле-на-nftables-без-proxysh).

**С `--node-only` (обычный узел VPN) `proxy_agent` теперь ставится автоматически вместе с `node_agent`** - любой узел может служить `dnat_front` для пулов автопереключения (см. «Несколько прокси и несколько VPN» в [proxy-nodes.md](proxy-nodes.md)), а сам сервис лёгкий и не трогает VPN-трафик, пока не назначен фронтом явно из панели. Отказаться: флаг `--no-proxy-agent`. Раздел ниже актуален для случая отдельного RU-прокси без `node_agent` (только `--proxy-only`) или для ручной/повторной установки.

Полная схема: [proxy-nodes.md](proxy-nodes.md).

## Репозиторий на RU VPS

На машине с `proxy.sh` нужна **копия** AdminPanelAZ (панель на этом хосте не ставится). Обычно каталог `/opt/AdminPanelAZ`:

```bash
sudo apt update && sudo apt install -y git
sudo git clone https://github.com/shax0491/AdminPanelAZ_new.git /opt/AdminPanelAZ
cd /opt/AdminPanelAZ
```

Если репозиторий уже есть на другой машине — можно скопировать дерево (например `rsync`/`scp`) в `/opt/AdminPanelAZ`. Как обновлять агент потом — [Обновление агента](#обновление-агента).

## Рекомендуемый способ: install.sh

```bash
cd /opt/AdminPanelAZ   # или путь к репо
sudo ./install.sh --proxy-only --with-systemd -y
```

Или интерактивно: `sudo ./install.sh` → пункт **«Только proxy_agent (RU-прокси)»**.

Установщик сам:

1. Создаст `backend/proxy_agent.env` (права `600`) и сгенерирует `PROXY_AGENT_API_KEY`
2. Поставит и запустит systemd-сервис `adminpanelaz-proxy`
3. Покажет ключ и порт — их нужно указать в панели (**Узлы → тип Прокси**)

Ключ хранится только в `backend/proxy_agent.env`, в unit-файле systemd его нет (подробнее — [uzly.md](uzly.md#api-ключ-агента-где-хранится-и-как-сменить)). Повторная установка сохраняет существующий ключ и mTLS: мастер спрашивает «На сервере уже есть PROXY_AGENT_API_KEY — оставить его…?».

Откройте порт **9101** только с IP панели (firewall хостера / `ufw`). Мастер установки при выборе firewall может предложить правило для proxy_agent. Модуль **Прокси-узлы** в панели по умолчанию выключен — включите в **Настройки → Разделы панели**.

DESTINATION меняется в действующих правилах (iptables или nftables), без повторного запуска `proxy.sh`.

## Реле на nftables (без proxy.sh)

С версии **1.4.0** агент работает и с родными таблицами nftables. Включать ничего не нужно: он сам читает `nft -a list ruleset ip` и ищет правила `dnat to`. Таблицы, которыми управляет iptables-nft (`nat`, `filter`, `mangle`, `raw`, `security`), он пропускает: их обслуживает ветка iptables.

Пример `/etc/nftables.conf` на реле, где `203.0.113.10` — VPN-узел:

```nft
table ip relay {
  chain prerouting {
    type nat hook prerouting priority dstnat;
    udp dport { 51820, 53443 } dnat to 203.0.113.10
  }
  chain postrouting {
    type nat hook postrouting priority srcnat;
    ip daddr 203.0.113.10 masquerade
  }
}
```

Пересылка пакетов должна быть включена: `net.ipv4.ip_forward=1` в `/etc/sysctl.d/`.

Что видно в панели: на карточке прокси-узла — чем заданы правила (`iptables`, `nftables` или оба) и список проброшенных портов.

Что происходит при смене DESTINATION:

1. Все правила `dnat` меняются одной транзакцией nft: применяются целиком или не применяются совсем. В `snat`/`masquerade` новый адрес добавляется к старому.
2. Новый адрес записывается в `/etc/nftables.conf` и подключённые через `include` файлы, чтобы пережить перезагрузку. Рядом остаётся копия `*.bak-panel`.
3. Файл проверяется командой `nft -c -f`. Если проверка не прошла, возвращаются и файлы, и действующие правила.

Особенности:

- Если действующих правил нет в файле конфигурации, панель предупредит: после перезагрузки вернётся старый адрес.
- Адрес, на который на этом сервере уже есть другой проброс nftables, панель не примет (ошибка 409): после слияния правила двух узлов было бы не разделить.
- Если реле обслуживает несколько узлов, задайте `PROXY_AGENT_ONLY_DEST`, иначе агент не выбирает узел наугад. См. [Несколько узлов через одно реле](#несколько-узлов-через-одно-реле).
- Конфигурация лежит в другом месте — укажите путь в `PROXY_AGENT_NFT_CONF`.

### Фронт `dnat_front` без proxy.sh

Для [автопереключения](failover.md) `proxy.sh` тоже не нужен: правила фронта агент создаёт сам. Но ставит он их командой `iptables`, поэтому она должна быть в системе (подойдёт и вариант iptables-nft, который идёт в Debian и Ubuntu). На сервере, где есть только `nft`, смена DESTINATION работает, а назначить его фронтом не получится:

```bash
sudo apt install -y iptables iptables-persistent conntrack
```

`iptables-persistent` сохраняет правила после перезагрузки, `conntrack` ускоряет переключение уже подключённых клиентов.

## Ручная установка (если нужно)

1. Ключ: `openssl rand -hex 32`
2. `backend/proxy_agent.env` из `backend/proxy_agent.env.example`
3. `sudo PROXY_AGENT_API_KEY='…' ./scripts/install-proxy-systemd.sh && sudo systemctl start adminpanelaz-proxy`

Скрипт записывает переданный ключ в `proxy_agent.env` и выставляет файлу права `600`, но только если там ещё нет ключа или стоит заглушка `change-me…`. Уже заданный ключ не перезаписывается — меняйте его в файле ([Смена API-ключа](#смена-api-ключа)).

## Параметры `proxy_agent.env`

Файл создаёт установщик; образец — `backend/proxy_agent.env.example`. Основные переменные:

| Переменная | Смысл |
|------------|--------|
| `PROXY_AGENT_API_KEY` | Ключ для панели (`X-Node-Key`); минимум 24 символа. Хранится только здесь |
| `PROXY_AGENT_HOST` / `PROXY_AGENT_PORT` | Слушать адрес и порт (по умолчанию `0.0.0.0` / **9101**) |
| `PROXY_AGENT_ALLOWED_IPS` | Опционально: список CIDR/IP, с которых принимать запросы (например IP панели `203.0.113.10/32`). Пусто — без доп. фильтра по IP (остаётся ключ / mTLS) |
| `PROXY_AGENT_STATE_DIR` | Каталог состояния агента |
| `PROXY_AGENT_ONLY_DEST` | IPv4 узла, за который отвечает этот агент; нужен, если реле обслуживает несколько узлов |
| `PROXY_AGENT_NFT_CONF` | Файл конфигурации nftables (по умолчанию `/etc/nftables.conf`) |
| `PROXY_AGENT_MODE` | Обычно `prod` |

После правок env: `sudo systemctl restart adminpanelaz-proxy`.

## Несколько узлов через одно реле

Если один RU-хост проксирует сразу несколько узлов VPN, для каждого узла можно завести свою карточку в панели: на хосте запускается по агенту на узел, каждый на своём порту. Агент показывает и меняет только правила (iptables или nftables), где встречается IPv4 «его» узла:

```bash
sudo ./scripts/proxy-agent-add-instance.sh 9102 203.0.113.10   # агент на 9102 отвечает за узел 203.0.113.10
sudo ./scripts/proxy-agent-add-instance.sh 9103 203.0.113.20
```

Если реле выделяет узлу свои порты (сотня 6N00…6N06), укажите её начало третьим аргументом (`... 9102 203.0.113.10 6100`) или в `PROXY_AGENT_RELAY_PORT_BASE`. Тогда в «Адресах подключения» узла достаточно имени реле без порта: порты профилей панель рассчитает сама.

Скрипт копирует `proxy_agent.env` (тот же ключ), задаёт порт, каталог состояния и `PROXY_AGENT_ONLY_DEST`, создаёт unit `adminpanelaz-proxy-<порт>`. Для каждого узла нужны свои правила DNAT/SNAT с его IPv4 (SNAT `-d <IPv4 узла>` достаточно, чтобы агент определил DESTINATION). В панели добавьте прокси-узлы с тем же хостом и разными портами, привязав каждый к своему узлу VPN. Порты агентов откройте только для IP панели.

Если DESTINATION такого агента сменить через панель, обновите и `PROXY_AGENT_ONLY_DEST` в его env-файле.

## mTLS (опционально)

В `proxy_agent.env`:

```env
PROXY_AGENT_MTLS_ENABLED=true
PROXY_AGENT_MTLS_SERVER_CERT=/etc/adminpanelaz/mtls/agent.crt
PROXY_AGENT_MTLS_SERVER_KEY=/etc/adminpanelaz/mtls/agent.key
PROXY_AGENT_MTLS_CA_CERT=/etc/adminpanelaz/mtls/ca.crt
```

Сертификаты — как для VPN node agent (`scripts/generate-mtls-certs.sh`). Затем: `sudo systemctl restart adminpanelaz-proxy`.

## Смена API-ключа

Для прокси-узлов ключ меняется только вручную: кнопки **Ключ** у прокси-узла нет, панель отклоняет ротацию его ключа, автоматическая ротация (`NODE_API_KEY_ROTATION_DAYS`) прокси-узлы не затрагивает.

1. Новый ключ: `openssl rand -hex 32` (минимум 24 символа).
2. На RU VPS замените значение `PROXY_AGENT_API_KEY=` в `backend/proxy_agent.env`.
3. `sudo systemctl restart adminpanelaz-proxy` — с этого момента агент принимает только новый ключ.
4. В панели: **Узлы** → карточка прокси-узла → **Изменить** → поле **API-ключ** → новый ключ → **Сохранить**, затем **Здоровье**.

**После обновления до 2.26.0 смените ключ** — до этого ключ лежал в unit-файле `/etc/systemd/system/adminpanelaz-proxy.service`, который может прочитать любой пользователь сервера.

## Обновление агента

Кнопки **Обновить** у прокси-узла в панели нет — агент обновляется на RU VPS:

```bash
cd /opt/AdminPanelAZ
sudo git pull
sudo systemctl restart adminpanelaz-proxy
```

При старте агент переписывает устаревший unit `adminpanelaz-proxy` из шаблона репозитория и переносит ключ из unit'а в `proxy_agent.env`, если там его ещё нет. Сделать это вручную можно командой `sudo ./scripts/refresh-systemd-units.sh`. После обновления до 2.26.0 [смените ключ](#смена-api-ключа).

## Полезные команды

```bash
journalctl -u adminpanelaz-proxy -f
sudo systemctl restart adminpanelaz-proxy
sudo systemctl status adminpanelaz-proxy
```

[← Прокси (полная схема)](proxy-nodes.md) · [Узлы](uzly.md) · [Все руководства](README.md)
