"""Dashboard endpoints for Telegram Mini App."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.orm import Session

from app.auth import require_tg_mini_admin
from app.database import get_db
from app.models import Node, User, VpnConfig
from app.routers.monitoring import _build_monitoring_overview
from app.services.wireguard_status import wireguard_peer_is_online

router = APIRouter()

_PEER_FIELDS = {"client_name", "public_key", "transfer_rx", "transfer_tx", "latest_handshake"}


@router.get("/dashboard")
def mini_dashboard(
    node_ids: str = Query(default="", pattern=r"^(\d+(,\d+)*)?$", max_length=2000),
    _: User = Depends(require_tg_mini_admin),
    db: Session = Depends(get_db),
):
    """Кто в сети на выбранных узлах (пусто - на всех): те же данные, что в мониторинге веб-панели."""
    vpn_nodes = [
        node for node in db.query(Node).order_by(Node.name).all() if (node.node_kind or "vpn") == "vpn"
    ]
    labels = {node.id: node.label for node in vpn_nodes}
    chosen = {int(part) for part in node_ids.split(",") if part}
    if chosen - labels.keys():
        raise HTTPException(status_code=404, detail="Узел не найден. Обновите страницу.")
    everything = not chosen or chosen == labels.keys()
    selected = chosen or set(labels)
    # dedupe складывает клиента HA-группы в одну строку; для части узлов нужны сеансы каждого узла
    overview = _build_monitoring_overview(db, scope="all", ha_mode="dedupe" if everything else "raw")

    def here(rows: list) -> list:
        return [row for row in rows if row.node_id in selected]

    def dump(row, fields: set[str]) -> dict:
        node_id = row.active_node_id or row.node_id
        return row.model_dump(include=fields) | {"node_id": node_id, "node_name": labels.get(node_id, row.node_name)}

    openvpn = here(overview.openvpn_clients)
    payload: dict = {
        "connected_openvpn": len(openvpn),
        "openvpn_clients": [dump(row, {"common_name", "bytes_received", "bytes_sent"}) for row in openvpn],
    }
    for protocol in ("wireguard", "amneziawg2", "amneziawg3"):
        peers = here(getattr(overview, f"{protocol}_peers"))
        online = [peer for peer in peers if wireguard_peer_is_online(peer)]
        payload[f"connected_{protocol}"] = len(online)
        payload[f"total_{protocol}_peers"] = len(peers)
        payload[f"{protocol}_peers"] = [dump(peer, _PEER_FIELDS) for peer in online]

    summaries = {row.node_id: row for row in overview.nodes_summary}
    return payload | {
        "nodes": [
            {
                "id": node_id,
                "name": label,
                "online": sum(
                    getattr(summaries[node_id], f"connected_{protocol}")
                    for protocol in ("openvpn", "wireguard", "amneziawg2", "amneziawg3")
                )
                if node_id in summaries
                else 0,
                "error": summaries[node_id].error if node_id in summaries else None,
            }
            for node_id, label in labels.items()
        ],
        "total_configs": db.query(VpnConfig).filter(VpnConfig.node_id.in_(selected)).count(),
        "server_ip": summaries[next(iter(selected))].server_ip if len(selected) == 1 and selected <= summaries.keys() else None,
        "timestamp": overview.timestamp.isoformat(),
    }
