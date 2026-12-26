"""Файлы маршрутов для роутеров доступны и при выключенном модуле «Маршрутизация»; Fastly есть в провайдерах и в настройках узла."""
from app.services.antizapret_params import ANTIZAPRET_PARAMS
from app.services.cidr.constants import IP_FILES
from app.services.cidr.pipeline import provider_sources
from app.services.feature_guards import _modules_for_path


def test_route_results_not_gated_by_routing_module():
    assert not _modules_for_path("/api/routing/results")
    assert not _modules_for_path("/api/routing/results/keenetic_wg")
    assert _modules_for_path("/api/routing/providers") == ("routing",)


def test_fastly_is_a_provider_with_node_flag():
    assert "fastly-ips.txt" in IP_FILES
    assert provider_sources.PROVIDER_SOURCES["fastly-ips.txt"]
    assert any(p["env"] == "FASTLY_INCLUDE" for p in ANTIZAPRET_PARAMS)
