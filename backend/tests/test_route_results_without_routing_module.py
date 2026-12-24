"""Файлы маршрутов для роутеров доступны и при выключенном модуле «Маршрутизация»; Fastly не предлагается."""
from app.services.cidr.constants import IP_FILES
from app.services.cidr.pipeline import provider_sources
from app.services.feature_guards import _modules_for_path


def test_route_results_not_gated_by_routing_module():
    assert not _modules_for_path("/api/routing/results")
    assert not _modules_for_path("/api/routing/results/keenetic_wg")
    assert _modules_for_path("/api/routing/providers") == ("routing",)


def test_fastly_is_not_a_provider():
    assert "fastly-ips.txt" not in IP_FILES
    assert "fastly-ips.txt" not in str(vars(provider_sources))
