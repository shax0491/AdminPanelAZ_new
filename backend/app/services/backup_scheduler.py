"""Scheduled auto-backup and runtime backup cleanup workers."""

import asyncio
import html
import logging
import os
from contextlib import ExitStack
from datetime import datetime, timezone
from pathlib import Path

from app.database import SessionLocal
from app.models import Node, User, UserRole
from app.services.app_setting_store import _get_setting, _set_setting
from app.services.admin_notify import admin_notify_service
from app.services import backup_telegram_privacy as privacy
from app.services.backup_manager import BackupManager
from app.services.backup_telegram_privacy import TelegramBackupTooLarge, telegram_backup_payload
from app.services.cidr.pipeline.file_pipeline import _prune_runtime_backups
from app.services.feature_guards import get_feature_service
from app.services.feature_toggles import FeatureToggleService
from app.services.node_manager import get_active_adapter, get_adapter_for_node, is_vpn_node
from app.services.notify_time import format_notify_when, resolve_notify_timezone
from app.services.telegram import send_tg_document, send_tg_media_group
from app.services.telegram_recipients import get_setting_chat_ids
from app.services.background_gate import run_long_background_step
from app.services.traffic_limit import human_bytes

logger = logging.getLogger(__name__)


def _is_backups_enabled() -> bool:
    """Runtime gate — FEATURE_BACKUPS_ENABLED / backups can flip without restart."""
    from app.services.feature_guards import get_feature_service

    return get_feature_service().is_enabled("backups")


_LAST_ERROR_KEY = "backup_auto_last_error"


def _record_auto_backup_failure(db, exc: Exception) -> None:
    """Keep the schedule due (retry next tick) and tell the admin once per failure streak."""
    logger.warning("Auto-backup failed: %s", exc, exc_info=True)
    _record_auto_backup_error(db, f"{type(exc).__name__}: {exc}")


def _record_auto_backup_error(db, error: str, *, settings_key: str = "settings_backup_auto_failed") -> None:
    error = error[:300]
    first_failure = not _get_setting(db, _LAST_ERROR_KEY, "")
    _set_setting(db, _LAST_ERROR_KEY, error)
    db.commit()
    if not first_failure:
        return
    try:
        admin_notify_service.send_settings_change(
            db,
            actor_username="system",
            settings_key=settings_key,
            details=error,
        )
    except Exception as notify_exc:
        logger.warning("Auto-backup failure notify failed: %s", notify_exc)


MEDIA_GROUP_MAX_FILES = 10


class AutoBackupMessage:
    """Архивы одного запуска для одного сообщения в Telegram и сводка к ним."""

    def __init__(self) -> None:
        self.files: list[tuple[str, Path, str]] = []  # подпись, путь, имя файла
        self.failed: list[tuple[str, str]] = []  # подпись, причина

    def caption(self, sent: list[tuple[str, Path, str]], when: str) -> str:
        head = f"<b>Авто-бэкап</b> · {when}"
        done = [f"✅ {html.escape(label)}: {human_bytes(path.stat().st_size)}" for label, path, _ in sent]
        failed = [f"⚠️ {html.escape(label)}: {reason}" for label, reason in self.failed]
        lines = [head, *done, *failed]
        if len("\n".join(lines)) > 1000:  # предел подписи в Telegram: 1024 знака
            lines = [head, f"✅ Архивов: {len(sent)}", *([f"⚠️ Не собрано: {len(failed)}"] if failed else [])]
        return "\n".join(lines)


def _group_chunks(files: list[tuple[str, str]]) -> list[list[tuple[str, str]]]:
    """До 10 файлов и не больше предела одного запроса: столько же пропускает и узел-ретранслятор."""
    chunks: list[list[tuple[str, str]]] = []
    total = 0
    limit = privacy.TELEGRAM_UPLOAD_LIMIT_BYTES - 64 * 1024  # запас на границы и заголовки multipart
    for path, name in files:
        size = os.path.getsize(path)
        if not chunks or len(chunks[-1]) == MEDIA_GROUP_MAX_FILES or total + size > limit:
            chunks.append([])
            total = 0
        chunks[-1].append((path, name))
        total += size
    return chunks


def _send_auto_backup(db, token: str, chat_ids: list[str], message: AutoBackupMessage) -> list[str]:
    """Все архивы запуска одним сообщением; возвращает тексты ошибок доставки."""
    errors: list[str] = []
    with ExitStack() as stack:
        recipients: list[str] = []
        ready: list[tuple[str, str]] = []
        sent_files: list[tuple[str, Path, str]] = []
        for label, path, name in message.files:
            try:
                recipients, send_path, send_name = stack.enter_context(
                    telegram_backup_payload(db, chat_ids, path, original_filename=name)
                )
            except TelegramBackupTooLarge as exc:
                logger.warning("Auto-backup not sent to Telegram: %s", exc)
                errors.append(str(exc))
                message.failed.append((label, "больше лимита Telegram, архив остался на сервере"))
                continue
            ready.append((str(send_path), send_name))
            sent_files.append((label, path, name))
        if not recipients:
            return errors
        db.commit()  # отправка долгая: чтение базы на это время закрываем
        chunks = _group_chunks(ready)
        admins = db.query(User).filter(User.role == UserRole.admin, User.telegram_id.isnot(None)).all()
        caption = message.caption(sent_files, format_notify_when(resolve_notify_timezone(users=admins)))
        db.commit()
        failed = 0
        for chat_id in recipients:
            ok = True
            for chunk in chunks:
                text = caption if chunk is chunks[-1] else ""
                if len(chunk) == 1:  # медиагруппа бывает только из 2-10 файлов
                    path, name = chunk[0]
                    sent = send_tg_document(token, chat_id, path, caption=text, run_async=False, filename=name)
                else:
                    sent = send_tg_media_group(token, chat_id, chunk, text)
                ok = bool(sent) and ok
            failed += not ok
    if failed:
        logger.warning("Auto-backup Telegram send failed: chats=%d files=%d", failed, len(ready))
        errors.append(f"Авто-бэкап не отправлен в Telegram: чатов с ошибкой отправки — {failed}")
    return errors


def _should_run(last_run_key: str, interval_days: int, db) -> bool:
    last_raw = _get_setting(db, last_run_key, "")
    if not last_raw:
        return True
    try:
        last = datetime.fromisoformat(last_raw.replace("Z", "+00:00"))
    except ValueError:
        return True
    elapsed = (datetime.now(timezone.utc) - last).total_seconds()
    return elapsed >= interval_days * 86400


def layer_failure(layer: str, exc: Exception) -> str:
    return f"{layer}: {getattr(exc, 'detail', None) or exc or type(exc).__name__}"


def _has_nodes(db) -> bool:
    return db.query(Node.id).first() is not None


def collect_backup_config_contents(db, failures: list[str] | None = None) -> dict[str, str] | None:
    try:
        adapter = get_active_adapter(db)
        return {
            fname: adapter.read_config_file(fname)
            for fname in BackupManager.CONFIG_FILES
        }
    except Exception as exc:
        logger.warning("Could not read AntiZapret lists for auto-backup: %s", exc)
        if failures is not None and _has_nodes(db):
            failures.append(layer_failure("списки AntiZapret", exc))
        return None


def collect_awg2_backup_archive(db, failures: list[str] | None = None) -> bytes | None:
    """Export the AZ-AWG2 overlay; an export error is appended to ``failures`` so the caller can report it."""
    if not get_feature_service().is_enabled("awg2"):
        return None
    try:
        adapter = get_active_adapter(db)
        try:
            db.commit()
        except Exception:  # noqa: BLE001 - closing read transaction before the node call is best-effort
            db.rollback()
        health = adapter.get_awg2_health()
        if not isinstance(health, dict) or not health.get("installed"):
            return None
        return adapter.export_awg2_backup()
    except Exception as exc:
        # AWG 2.0 стоит из AntiZapret, без оверлея AZ-AWG2: его ключи уже лежат в архиве самого узла
        if "AZ-AWG2 replica is not installed" in str(exc):
            return None
        logger.warning("Could not export AZ-AWG2 overlay for backup: %s", exc)
        if failures is not None:
            failures.append(layer_failure("AWG 2.0", exc))
        return None


def collect_awg3_backup_archive(db, failures: list[str] | None = None) -> bytes | None:
    if not get_feature_service().is_enabled("awg3"):
        return None
    try:
        adapter = get_active_adapter(db)
        health = adapter.awg3_health()
        if not isinstance(health, dict) or not health.get("tools_present"):
            return None
        return adapter.export_awg3_backup()
    except Exception as exc:
        logger.warning("Could not export AZ-AWG3 layer for backup: %s", exc)
        if failures is not None:
            failures.append(layer_failure("AmneziaWG 3", exc))
        return None


def _backup_antizapret_nodes(db, failures: list[str], stack: ExitStack, message: AutoBackupMessage | None) -> None:
    """Archive every VPN node, not only the one selected in the panel; one silent node does not stop the rest.

    Archives for ``message`` stay readable until ``stack`` closes.
    """
    for node in db.query(Node).order_by(Node.id).all():
        if not is_vpn_node(node):
            continue
        try:
            adapter = get_adapter_for_node(node)
            az_result = adapter.create_antizapret_backup()
            if message is None:
                continue
            if not az_result.get("archive_path"):
                raise RuntimeError("узел не вернул архив")
            archive_name = az_result.get("archive_name") or Path(az_result["archive_path"]).name
            local_archive = stack.enter_context(adapter.antizapret_backup_file(az_result))
            message.files.append((node.label, Path(local_archive), archive_name))
        except Exception as exc:
            logger.warning("Auto AntiZapret backup of node %s failed: %s", node.name, exc)
            failures.append(layer_failure(f"бэкап AntiZapret, {node.label}", exc))
            if message is not None:
                message.failed.append((node.label, "архив не собран"))


def _run_auto_backup_once(
    *,
    app_root: Path,
    backup_root: Path,
    db_path: Path,
    env_path: Path,
    cidr_db_path: Path | None,
) -> None:
    if not _is_backups_enabled():
        logger.debug("backup_scheduler skipped — backups disabled")
        return
    db = SessionLocal()
    try:
        if _get_setting(db, "backup_auto_enabled", "false") != "true":
            return
        days = int(_get_setting(db, "backup_auto_days", "7") or "7")
        if not _should_run("backup_auto_last_run", days, db):
            return
        manager = BackupManager(
            app_root=app_root,
            backup_root=backup_root,
            db_path=db_path,
            env_path=env_path,
            cidr_db_path=cidr_db_path,
        )
        retention = int(_get_setting(db, "backup_retention", "5") or "5")
        layer_failures: list[str] = []
        config_contents = collect_backup_config_contents(db, layer_failures)
        awg2_archive = None
        if _get_setting(db, "backup_awg2_enabled", "true") == "true":
            awg2_archive = collect_awg2_backup_archive(db, layer_failures)
        awg3_archive = None
        if _get_setting(db, "backup_awg3_enabled", "true") == "true":
            awg3_archive = collect_awg3_backup_archive(db, layer_failures)
        try:
            result = manager.create_backup(
                include_configs=bool(config_contents),
                config_contents=config_contents,
                retention=retention,
                awg2_archive=awg2_archive,
                awg3_archive=awg3_archive,
            )
        except Exception as exc:
            _record_auto_backup_failure(db, exc)
            return
        now_str = datetime.now(timezone.utc).isoformat()
        _set_setting(db, "backup_auto_last_run", now_str)
        _set_setting(db, _LAST_ERROR_KEY, "")
        # Архив уже создан: сбой отправки или уведомления не должен запускать бэкап заново через час.
        db.commit()
        telegram_errors: list[str] = []
        token, chat_ids = "", []
        if _get_setting(db, "backup_telegram_enabled", "false") == "true" and get_feature_service().is_enabled("telegram"):
            token = _get_setting(db, "telegram_bot_token")
            chat_ids = get_setting_chat_ids(lambda key, default="": _get_setting(db, key, default))
        message = AutoBackupMessage() if token and chat_ids else None
        with ExitStack() as stack:
            if message is not None:
                message.files.append(("Панель", manager.get_backup_path(result["file_name"]), result["file_name"]))
            if _get_setting(db, "backup_az_enabled", "true") == "true":
                _backup_antizapret_nodes(db, layer_failures, stack, message)
            if message is not None:
                telegram_errors += _send_auto_backup(db, token, chat_ids, message)
        if layer_failures:
            _record_auto_backup_error(
                db,
                "; ".join(layer_failures + telegram_errors),
                settings_key="settings_backup_incomplete",
            )
        elif telegram_errors:
            _record_auto_backup_error(db, "; ".join(telegram_errors), settings_key="settings_backup_telegram_failed")
        db.commit()
        logger.info("Auto-backup created: %s", result["file_name"])
    finally:
        db.close()


async def run_backup_scheduler_loop(
    app_root: Path,
    backup_root: Path,
    db_path: Path,
    env_path: Path,
    cidr_db_path: Path | None = None,
):
    """Background loop: check every hour if auto-backup should run."""
    while True:
        try:
            await asyncio.sleep(3600)
            # Archiving the panel DB and uploading to Telegram take seconds to minutes.
            await run_long_background_step(
                _run_auto_backup_once,
                app_root=app_root,
                backup_root=backup_root,
                db_path=db_path,
                env_path=env_path,
                cidr_db_path=cidr_db_path,
            )
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            logger.warning("Auto-backup scheduler error: %s", exc)


async def run_runtime_backup_cleanup_loop(env_path: Path):
    """Background loop: prune stale CIDR runtime backup directories hourly."""
    toggles = FeatureToggleService(env_path)
    while True:
        try:
            await asyncio.sleep(3600)
            if not toggles.is_enabled("runtime_backup_cleanup"):
                continue
            removed = await run_long_background_step(_prune_runtime_backups)
            if removed:
                logger.info("Runtime backup cleanup removed %d director(ies)", len(removed))
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            logger.warning("Runtime backup cleanup error: %s", exc)
