"""DESTINATION реле в нативных таблицах nftables (сервер без proxy.sh: правила dnat/snat лежат в /etc/nftables.conf).

Разбор и планы - чистые функции; запускает команды только ``apply_retarget`` и ``read_ruleset``.
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
from pathlib import Path

NFT_CONF = Path(os.environ.get("PROXY_AGENT_NFT_CONF", "/etc/nftables.conf"))
# таблицы, которыми управляет iptables-nft: их читает и меняет iptables_dest
_IPTABLES_TABLES = {"nat", "filter", "mangle", "raw", "security"}
_IPV4 = r"\d{1,3}(?:\.\d{1,3}){3}"
_DNAT_RE = re.compile(rf"\bdnat to ({_IPV4})(?::(\d+))?(?![\d.-])")
_PORT_RE = re.compile(r"\b(tcp|udp) dport (\{[^}]*\}|[\d-]+)")
_INCLUDE_RE = re.compile(r'(?m)^\s*include\s+"([^"]+)"')


class NftApplyError(RuntimeError):
    """nft не принял изменение; действующие правила остались прежними."""


def parse_ruleset(text: str) -> list[dict]:
    """``nft -a list ruleset ip`` -> правила [{table, chain, rule, handle}] без таблиц iptables-nft."""
    rules: list[dict] = []
    table = chain = None
    for raw in text.splitlines():
        line = raw.strip()
        if match := re.match(r"table (\S+) (\S+) \{", line):
            table = match[2] if match[1] == "ip" and match[2] not in _IPTABLES_TABLES else None
            chain = None
        elif match := re.match(r"chain (\S+) \{", line):
            chain = match[1]
        elif table and chain and (match := re.match(r"(.+?) # handle (\d+)$", line)):
            rules.append({"table": table, "chain": chain, "rule": match[1], "handle": int(match[2])})
    return rules


def dnat_rules(rules: list[dict], ip: str | None = None) -> list[dict]:
    """Проброшенные порты для показа: [{proto, port, to}]; ip - только правила на этот узел."""
    found = []
    for item in rules:
        target = _DNAT_RE.search(item["rule"])
        if not target or (ip and target[1] != ip):
            continue
        port = _PORT_RE.search(item["rule"])
        found.append(
            {
                "proto": port[1] if port else "ip",
                "port": port[2] if port else "*",
                "to": f"{target[1]}:{target[2]}" if target[2] else target[1],
            }
        )
    return found


def destinations(rules: list[dict]) -> set[str]:
    return {match[1] for item in rules if (match := _DNAT_RE.search(item["rule"]))}


def _word(ip: str) -> str:
    return rf"(?<![\d.]){re.escape(ip)}(?![\d.])"


def retarget_line(line: str, old: str, new: str) -> str:
    """Правило или строка конфига с новым узлом: dnat меняется, в snat/masquerade новый адрес добавляется к старому."""
    if re.search(r"\bdnat to\b", line):
        return re.sub(rf"(\bdnat to ){re.escape(old)}(?![\d.])", rf"\g<1>{new}", line)
    if not re.search(r"\b(snat to|masquerade)\b", line) or re.search(_word(new), line):
        return line
    line, count = re.subn(rf"(\bip daddr \{{[^}}]*?){_word(old)}", rf"\g<1>{old}, {new}", line, count=1)
    return line if count else re.sub(rf"(\bip daddr ){_word(old)}", rf"\g<1>{{ {old}, {new} }}", line, count=1)


def plan_retarget(rules: list[dict], old: str, new: str) -> tuple[str, str]:
    """Сценарии nft: (применить, откатить). Пустой первый - менять нечего."""
    forward, back = [], []
    for item in rules:
        changed = retarget_line(item["rule"], old, new)
        if changed == item["rule"]:
            continue
        head = f"replace rule ip {item['table']} {item['chain']} handle {item['handle']} "
        forward.append(head + changed)
        back.append(head + item["rule"])
    return "".join(f"{line}\n" for line in forward), "".join(f"{line}\n" for line in back)


def _run(args: list[str], stdin: str | None = None) -> subprocess.CompletedProcess:
    return subprocess.run(args, input=stdin, check=False, capture_output=True, text=True, timeout=30)


def read_ruleset() -> list[dict]:
    """Правила nftables этого хоста; [] - nft не установлен или не отвечает."""
    try:
        proc = _run(["nft", "-a", "list", "ruleset", "ip"])
    except (FileNotFoundError, subprocess.TimeoutExpired):
        return []
    return parse_ruleset(proc.stdout or "") if proc.returncode == 0 else []


def run_script(script: str) -> None:
    """Выполнить сценарий одной транзакцией nft: применяются все строки или ни одной."""
    try:
        proc = _run(["nft", "-f", "-"], script)
    except (FileNotFoundError, subprocess.TimeoutExpired) as exc:
        raise NftApplyError(f"nft недоступен: {exc}") from exc
    if proc.returncode != 0:
        raise NftApplyError(f"nft не принял правила: {(proc.stderr or '').strip()[:300]}")


def _conf_files(conf: Path) -> list[Path]:
    if not conf.is_file():
        return []
    files = [conf]
    for pattern in _INCLUDE_RE.findall(conf.read_text(encoding="utf-8")):
        path = Path(pattern)
        files += sorted(path.parent.glob(path.name))
    return [path for path in files if path.is_file()]


def restore_conf(before: dict[Path, str]) -> None:
    """Вернуть файлы, изменённые persist_retarget (следующий шаг не удался)."""
    for path, text in before.items():
        path.write_text(text, encoding="utf-8")


def persist_retarget(old: str, new: str, conf: Path | None = None) -> dict[Path, str]:
    """Записать новый узел в конфиг nftables (и его include), чтобы он пережил перезагрузку. Копия - рядом, *.bak-panel.

    Возвращает прежний текст изменённых файлов; {} - узла в конфиге нет."""
    conf = conf or NFT_CONF
    before: dict[Path, str] = {}
    for path in _conf_files(conf):
        text = path.read_text(encoding="utf-8")
        changed = "\n".join(
            line if line.lstrip().startswith("#") else retarget_line(line, old, new) for line in text.split("\n")
        )
        if changed == text:
            continue
        shutil.copy2(path, path.with_name(path.name + ".bak-panel"))
        before[path] = text
        path.write_text(changed, encoding="utf-8")
    if not before:
        return before
    try:
        check = _run(["nft", "-c", "-f", str(conf)])
        error = (check.stderr or "").strip() if check.returncode else ""
    except (FileNotFoundError, subprocess.TimeoutExpired) as exc:
        error = str(exc)
    if error:
        restore_conf(before)
        raise NftApplyError(f"{conf} не прошёл проверку nft: {error[:300]}")
    return before
