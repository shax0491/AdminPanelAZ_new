"""Tests for OpenVPN profile helpers (no automatic cert re-issue)."""

from unittest.mock import MagicMock

from app.services.openvpn_pki import ProfileCertIssue, ProfileValidationResult
from app.services.openvpn_profile_repair import (
    recreate_openvpn_profiles,
    finalize_openvpn_profiles_after_add,
    validate_openvpn_profiles,
)


def test_recreate_openvpn_profiles_calls_client_sh_7_only():
    adapter = MagicMock()

    result = recreate_openvpn_profiles(adapter)

    adapter.recreate_profiles.assert_called_once()
    adapter.add_openvpn_client.assert_not_called()
    assert result.success
    assert result.recreated
