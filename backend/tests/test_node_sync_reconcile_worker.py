import json
from unittest.mock import MagicMock, patch

from app.models import SyncStatus
from app.services.node_sync import reconcile_worker


def _make_group(*, sync_status=SyncStatus.synced, last_verify_result=None):
    group = MagicMock()
    group.id = 1
    group.name = "test-ha"
    group.shared_domain = "vpn.example.com"
    group.sync_mode = "auto"
    group.sync_status = sync_status
    group.last_verify_result = last_verify_result
    group.last_sync_error = None
    return group


def test_live_runtime_mismatches_heal_through_crypto_sync():
    verify_result = {
        "replicas": [
            {"mismatches": [{"kind": "wireguard_peers"}, {"kind": "awg2_clients"}]},
        ]
    }

    assert reconcile_worker.classify_heal_actions(verify_result) == ({"crypto_sync"}, False)
