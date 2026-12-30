"""Background node health polling — keeps node status and metadata up to date."""

import asyncio
import logging
from concurrent.futures import ThreadPoolExecutor
from contextlib import nullcontext

from fastapi import HTTPException

from app.config import get_settings
from app.database import SessionLocal
from app.models import Node
from app.services.node_key_rotation import complete_pending_key_rotation
from app.services.node_manager import check_node_health, update_node_from_health
from app.services.dual_stack_panel import audit_node_network, probe_relay_link
from app.services.background_gate import run_background_step
from app.services.node_watch import collect_node_watch, collect_panel_host_watch

logger = logging.getLogger(__name__)

# Аудит и пробы каналов занимают 4-13 с на узел: по очереди проход растягивался на ~4 минуты,
# и один потерянный опрос выглядел как 8 минут офлайна.
POLL_WORKERS = 8
_LINK_FAILURES = ("node_timeout", "node_unreachable")
# After this many skipped polls in a row the check waits for the node slot: constant
# monitoring requests would otherwise hide a dead node for as long as someone watches.
MAX_BUSY_SKIPS = 2
_busy_skips: dict[int, int] = {}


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
                await run_background_step(collect_panel_host_watch)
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


def _probe(node: Node) -> dict:
    """Health of one node; ``NodeHttpBusy`` when its slot is taken."""
    from app.services.node_http_gate import NodeHttpBusy, node_http_gate_nonblocking
    from app.services.node_link_errors import CODE_BUSY, parse_link_error_from_http_detail

    wait = _busy_skips.get(node.id, 0) >= MAX_BUSY_SKIPS
    try:
        with nullcontext() if wait else node_http_gate_nonblocking():
            return check_node_health(node)
    except HTTPException as exc:
        parsed = parse_link_error_from_http_detail(exc.detail)
        if parsed and parsed["code"] == CODE_BUSY:
            raise NodeHttpBusy(node.name) from exc
        raise


def _poll_node(node_id: int):
    from app.services.node_http_gate import NodeHttpBusy

    db = SessionLocal()
    name = node_id
    try:
        # Один сеанс БД на узел: пул не пересекается по объектам ORM.
        db.expire_on_commit = False
        node = db.get(Node, node_id)
        db.commit()
        if node is None:
            return
        name = node.name
        health = _probe(node)
        if health.get("error_code") in _LINK_FAILURES:
            # Новое соединение с другого порта: одиночная потеря в сети не должна ронять узел.
            logger.warning("Node %s: %s, retrying once", name, health.get("error_code"))
            health = _probe(node)
            logger.warning("Node %s: retry -> %s", name, health.get("status"))
        _busy_skips.pop(node_id, None)
        if node.api_key_pending_encrypted and (
            health.get("status") == "online" or health.get("error_code") == "node_auth"
        ):
            health = _finish_key_rotation(db, node, health)
        update_node_from_health(node, health, db)
        _replay_user_blocks(db, node)
        db.commit()
        if health.get("status") == "online":
            audit_node_network(db, node)
            probe_relay_link(db, node)
            collect_node_watch(db, node)
    except NodeHttpBusy:
        _busy_skips[node_id] = _busy_skips.get(node_id, 0) + 1
        logger.debug("Node health skipped for %s: agent slot busy", name)
    except Exception as exc:  # noqa: BLE001 - one node must not stop the rest of the tick
        db.rollback()
        logger.warning("Node health poll failed for %s: %s", name, exc)
    finally:
        db.close()


def _replay_user_blocks(db, node: Node) -> None:
    """Apply user suspend / traffic-limit blocks that were skipped while the node was offline."""
    from app.services.user_blocks import reconcile_user_blocks_for_node

    try:
        reconcile_user_blocks_for_node(db, node)
    except Exception as exc:  # noqa: BLE001 - health polling must survive; the next tick retries
        db.rollback()
        logger.warning("User block replay failed for node %s: %s", node.name, exc)


def _finish_key_rotation(db, node: Node, health: dict) -> dict:
    from app.services.node_http_gate import NodeHttpBusy, node_http_gate_nonblocking

    try:
        with node_http_gate_nonblocking():
            completed = complete_pending_key_rotation(db, node)
    except NodeHttpBusy:
        raise
    except Exception as exc:
        db.rollback()
        logger.warning("Node %s: API key rotation still pending: %s", node.name, exc)
        return health
    if not completed:
        return health
    logger.info("Node %s: finished interrupted API key rotation", node.name)
    try:
        with node_http_gate_nonblocking():
            return check_node_health(node)
    except NodeHttpBusy:
        logger.debug("Node %s: post-rotation health probe skipped: agent slot busy", node.name)
        return health
    except Exception as exc:  # noqa: BLE001 - rotation completed; health poll retries next tick
        logger.warning("Node %s: post-rotation health probe failed: %s", node.name, exc)
        return health
