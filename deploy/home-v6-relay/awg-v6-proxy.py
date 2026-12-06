#!/usr/bin/env python3
"""UDP/IPv4 -> UDP/IPv6 прокси для AWG 3 с самолечением.

Использование: awg-v6-proxy.py <порт-на-ВМ> <IPv6-узла> [порт-узла=51821]
На каждый клиентский адрес открывается свой IPv6-сокет. Если клиент отправил пакеты, а ответа нет дольше
SILENCE секунд, сокет переоткрывается с новым исходящим портом: часть потоков (по хешу порта) на пути
домашний провайдер -> хостер попадает в «чёрную дыру», новый порт обходит её. Простаивающие потоки закрываются через IDLE секунд.
"""
import select
import socket
import sys
import time

REOPENS = 0

SILENCE, IDLE = 2.0, 300.0
port, target = int(sys.argv[1]), sys.argv[2]
dport = int(sys.argv[3]) if len(sys.argv) > 3 else 51821

front = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
front.bind(("0.0.0.0", port))
flows = {}  # клиент -> [сокет v6, время первого неотвеченного пакета или 0, время последней активности]


def open_v6():
    s = socket.socket(socket.AF_INET6, socket.SOCK_DGRAM)
    s.bind(("::", 0))
    s.connect((target, dport))
    return s


while True:
    socks = [front] + [f[0] for f in flows.values()]
    ready, _, _ = select.select(socks, [], [], 1.0)
    now = time.time()
    for s in ready:
        if s is front:
            data, cli = front.recvfrom(65535)
            f = flows.get(cli)
            if f is None:
                f = flows[cli] = [open_v6(), 0.0, now]
            f[2] = now
            if not f[1]:
                f[1] = now
            f[0].send(data)
        else:
            cli = next((c for c, f in flows.items() if f[0] is s), None)
            try:
                data = s.recv(65535)
            except OSError:
                continue
            if cli is not None:
                flows[cli][1] = 0.0
                flows[cli][2] = now
                front.sendto(data, cli)
    for cli, f in list(flows.items()):
        if now - f[2] > IDLE:
            f[0].close(); del flows[cli]
        elif f[1] and now - f[1] > SILENCE:
            f[0].close(); f[0] = open_v6(); f[1] = now
            REOPENS += 1
            print(f"reopen #{REOPENS} клиент {cli[0]}:{cli[1]} -> порт {f[0].getsockname()[1]}", flush=True)  # новый порт; пакеты клиента всё равно придут повторно (WireGuard повторяет рукопожатие)
