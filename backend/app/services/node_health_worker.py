"""Background node health polling — keeps node status and metadata up to date."""

import asyncio
import logging
from concurrent.futures import ThreadPoolExecutor

from app.config import get_settings
from app.database import SessionLocal
from app.models import Node
from app.services.node_key_rotation import complete_pending_key_rotation
from app.services.node_manager import check_node_health, update_node_from_health
from app.services.dual_stack_panel import audit_node_network, probe_relay_link
from app.services.background_gate import run_background_step

logger = logging.getLogger(__name__)

# Аудит и пробы каналов занимают 4-13 с на узел: по очереди проход растягивался на ~4 минуты,
# и один потерянный опрос выглядел как 8 минут офлайна.
POLL_WORKERS = 8
_LINK_FAILURES = ("node_timeout", "node_unreachable")


def _is_node_health_sync_enabled() -> bool:
    """Runtime gate — NODE_HEALTH_SYNC_ENABLED can flip without relying on startup only."""
    return bool(get_settings().node_health_sync_enabled)


async def run_node_health_loop():
    """Health poll loop — re-checks NODE_HEALTH_SYNC_ENABLED each tick."""
    while True:
        settings = get_settings()
        interval = max(15, int(settings.node_health_sync_interval_seconds or 60))
        try:
            if not _is_node_health_sync_enabled():
                logger.debug("node_health skipped — NODE_HEALTH_SYNC_ENABLED disabled")
            else:
                await run_background_step(_poll_all_nodes)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            logger.warning("Node health poll error: %s", exc)
        await asyncio.sleep(interval)


def _poll_all_nodes():
    db = SessionLocal()
    try:
        node_ids = [node.id for node in db.query(Node).all()]
    finally:
        db.close()
    with ThreadPoolExecutor(max_workers=POLL_WORKERS) as pool:
        list(pool.map(_poll_node, node_ids))


def _poll_node(node_id: int):
    from app.services.node_http_gate import NodeHttpBusy, node_http_gate_nonblocking

    db = SessionLocal()
    name = node_id
    try:
        node = db.get(Node, node_id)
        if node is None:
            return
        name = node.name
        with node_http_gate_nonblocking():
            health = check_node_health(node)
            if health.get("error_code") in _LINK_FAILURES:
                # Новое соединение с другого порта: одиночная потеря в сети не должна ронять узел.
                logger.warning("Node %s: %s, retrying once", name, health.get("error_code"))
                health = check_node_health(node)
                logger.warning("Node %s: retry -> %s", name, health.get("status"))
        if node.api_key_pending_encrypted and (
            health.get("status") == "online" or health.get("error_code") == "node_auth"
        ):
            health = _finish_key_rotation(db, node, health)
        update_node_from_health(node, health, db)
        if health.get("status") == "online":
            audit_node_network(db, node)
            probe_relay_link(db, node)
    except NodeHttpBusy:
        logger.debug("Node health skipped for %s: agent slot busy", name)
    except Exception as exc:
        logger.debug("Node health poll failed for %s: %s", name, exc)
    finally:
        db.close()


def _finish_key_rotation(db, node: Node, health: dict) -> dict:
    try:
        if complete_pending_key_rotation(db, node):
            logger.info("Node %s: finished interrupted API key rotation", node.name)
            return check_node_health(node)
    except Exception as exc:
        db.rollback()
        logger.warning("Node %s: API key rotation still pending: %s", node.name, exc)
    return health
