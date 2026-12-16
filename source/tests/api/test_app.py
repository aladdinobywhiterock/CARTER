"""API v1 lecture seule : routes, isolation, délégation au noyau, garde-fous."""
from __future__ import annotations

import ast
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import pytest
from fastapi.testclient import TestClient

from api.app import FORMULA_VERSION, create_app
from api.auth import Principal, issue_token
from api.schemas import BookSnapshot

SECRET = "t" * 48
AS_OF = "2026-12-15T10:00:00+00:00"
OBSERVED = "2026-12-15T09:59:30+00:00"


def _portfolio(**overrides) -> dict:
    base = {
        "as_of": AS_OF,
        "horizon": "1d",
        "alpha": 0.95,
        "combo_rule": "unknown",
        "markets": [
            {
                "market_id": "MKT_A",
                "p_yes": 0.60,
                "observed_at": OBSERVED,
                "source": "user_import",
                "quality": "ok",
                "source_snapshot_id": "snap-a",
            },
            {
                "market_id": "MKT_B",
                "p_yes": 0.35,
                "observed_at": OBSERVED,
                "source": "user_import",
                "quality": "ok",
            },
        ],
        "legs": [
            {"market_id": "MKT_A", "side": 1, "quantity": 100.0, "unit_cost": 0.58},
            {"market_id": "MKT_B", "side": -1, "quantity": 50.0, "unit_cost": 0.62},
        ],
        "constraints": [{"kind": "excludes", "markets": ["MKT_A", "MKT_B"]}],
        "combos": [],
        "correlation": {
            "matrix": [[1.0, 0.25], [0.25, 1.0]],
            "version": "corr-test-1",
            "source": "user_import",
        },
    }
    base.update(overrides)
    return base


@pytest.fixture
def client() -> TestClient:
    return TestClient(create_app(secret=SECRET))


def _headers(tenant: str = "tenant-a", subject: str = "user-1") -> dict[str, str]:
    token = issue_token(SECRET, subject, tenant, ["viewer", "analyst"])
    return {"Authorization": f"Bearer {token}"}


# ---------------------------------------------------------------------------
# Authentification et enveloppes d'erreur
# ---------------------------------------------------------------------------
def test_requires_bearer_token(client: TestClient) -> None:
    response = client.post("/v1/risk-reports", json={"portfolio": _portfolio()})
    assert response.status_code == 401
    assert response.json()["error"]["code"] == "unauthenticated"
    assert response.headers["x-request-id"]


def test_rejects_invalid_token(client: TestClient) -> None:
    response = client.post(
        "/v1/risk-reports", json={"portfolio": _portfolio()},
        headers={"Authorization": "Bearer garbage"},
    )
    assert response.status_code == 401
    assert response.json()["error"]["code"] == "unauthenticated"


def test_unconfigured_secret_fails_closed() -> None:
    bare = TestClient(create_app(secret=None))
    response = bare.get("/v1/audit/abc", headers={"Authorization": "Bearer x"})
    assert response.status_code == 500
    assert response.json()["error"]["code"] == "server_misconfigured"


def test_validation_errors_use_normalized_envelope(client: TestClient) -> None:
    body = _portfolio()
    body["markets"][0]["p_yes"] = 1.5
    response = client.post("/v1/risk-reports", json={"portfolio": body}, headers=_headers())
    assert response.status_code == 422
    payload = response.json()
    assert payload["error"]["code"] == "validation_error"
    assert payload["error"]["details"] and "markets.0.p_yes" in payload["error"]["details"][0]
    assert payload["request_id"]


def test_unknown_extra_field_is_refused(client: TestClient) -> None:
    body = _portfolio()
    body["order_side"] = "buy"
    response = client.post("/v1/risk-reports", json={"portfolio": body}, headers=_headers())
    assert response.status_code == 422


# ---------------------------------------------------------------------------
# Rapport de risque
# ---------------------------------------------------------------------------
def test_creates_report_with_core_metrics(client: TestClient) -> None:
    response = client.post(
        "/v1/risk-reports", json={"portfolio": _portfolio()}, headers=_headers()
    )
    assert response.status_code == 201
    body = response.json()
    assert body["formula_version"] == FORMULA_VERSION
    assert body["horizon"] == "1d"
    assert body["as_of"] == AS_OF
    assert body["status"] == "validated"
    assert body["data_quality"] == "ok"
    assert body["staleness"]["status"] == "fresh"
    assert len(body["input_hash"]) == 64
    assert body["input_snapshot_ids"] == ["snap-a"]
    metrics = body["metrics"]
    assert metrics["es_max_status"] == "computed"
    assert isinstance(metrics["es_max"], float)
    # Deux marchés liés par « excludes » forment un seul bloc logique.
    assert len(metrics["blocks"]) == 1
    assert sorted(metrics["blocks"][0]["markets"]) == ["MKT_A", "MKT_B"]
    assert metrics["n_equiv_status"] in ("ok", "net_hedge")
    assert metrics["n_eff_signal_status"] in ("ok", "negative_dependence")


def test_report_is_deduplicated_by_input_hash(client: TestClient) -> None:
    headers = _headers()
    first = client.post("/v1/risk-reports", json={"portfolio": _portfolio()}, headers=headers)
    second = client.post("/v1/risk-reports", json={"portfolio": _portfolio()}, headers=headers)
    assert first.json()["report_id"] == second.json()["report_id"]


def test_report_roundtrip_and_owner_only_access(client: TestClient) -> None:
    created = client.post(
        "/v1/risk-reports", json={"portfolio": _portfolio()}, headers=_headers()
    ).json()
    report_id, score_id = created["report_id"], created["score_id"]

    own = client.get(f"/v1/risk-reports/{report_id}", headers=_headers())
    assert own.status_code == 200
    assert own.json()["report_id"] == report_id

    other_subject = client.get(f"/v1/risk-reports/{report_id}", headers=_headers(subject="user-2"))
    assert other_subject.status_code == 404
    other_tenant = client.get(f"/v1/risk-reports/{report_id}", headers=_headers(tenant="tenant-b"))
    assert other_tenant.status_code == 404

    audit = client.get(f"/v1/audit/{score_id}", headers=_headers())
    assert audit.status_code == 200
    audit_body = audit.json()
    assert audit_body["report_id"] == report_id
    assert audit_body["input_hash"] == created["input_hash"]
    assert audit_body["python_version"]
    assert audit_body["numpy_version"] == np.__version__
    assert audit_body["data_snapshot_manifest"][0]["market_id"] == "MKT_A"
    assert audit_body["review_status"] == "unreviewed"

    assert client.get(f"/v1/audit/{score_id}", headers=_headers(subject="user-2")).status_code == 404


def test_unavailable_quality_never_returns_metrics(client: TestClient) -> None:
    body = _portfolio()
    body["markets"][1]["quality"] = "empty"
    response = client.post("/v1/risk-reports", json={"portfolio": body}, headers=_headers())
    assert response.status_code == 201
    payload = response.json()
    assert payload["status"] == "unavailable"
    assert payload["data_quality"] == "empty"
    assert payload["metrics"] == {}
    assert payload["warnings"]


def test_stale_market_downgrades_status(client: TestClient) -> None:
    body = _portfolio(
        as_of="2026-12-15T12:00:00+00:00",
        markets=[
            {
                "market_id": "MKT_A", "p_yes": 0.6,
                "observed_at": "2026-12-15T08:00:00+00:00",
                "source": "user_import", "quality": "ok",
            }
        ],
        legs=[{"market_id": "MKT_A", "side": 1, "quantity": 10.0, "unit_cost": 0.5}],
        constraints=[], correlation=None,
    )
    response = client.post("/v1/risk-reports", json={"portfolio": body}, headers=_headers())
    payload = response.json()
    assert payload["staleness"]["status"] == "stale"
    assert payload["status"] == "stale"


def test_future_observation_is_refused(client: TestClient) -> None:
    body = _portfolio(
        markets=[
            {
                "market_id": "MKT_A", "p_yes": 0.6,
                "observed_at": "2026-12-16T00:00:00+00:00",
                "source": "user_import", "quality": "ok",
            }
        ],
        legs=[], constraints=[], correlation=None,
    )
    response = client.post("/v1/risk-reports", json={"portfolio": body}, headers=_headers())
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "data_inconsistency"


def test_duplicate_market_ids_are_refused(client: TestClient) -> None:
    body = _portfolio(
        markets=[
            {"market_id": "M", "p_yes": 0.4, "observed_at": OBSERVED, "source": "s", "quality": "ok"},
            {"market_id": "M", "p_yes": 0.5, "observed_at": OBSERVED, "source": "s", "quality": "ok"},
        ],
        legs=[], constraints=[], correlation=None,
    )
    response = client.post("/v1/risk-reports", json={"portfolio": body}, headers=_headers())
    assert response.status_code == 422
    assert "dupliqué" in " ".join(response.json()["error"]["details"])


def test_asymmetric_correlation_is_refused(client: TestClient) -> None:
    body = _portfolio(
        correlation={"matrix": [[1.0, 0.3], [0.2, 1.0]], "version": "v", "source": "s"}
    )
    response = client.post("/v1/risk-reports", json={"portfolio": body}, headers=_headers())
    assert response.status_code == 422


def test_quota_is_atomic_under_concurrent_requests() -> None:
    quota = type(create_app(secret=SECRET).state.quota)(limit=7, window_s=60.0)
    principal = Principal(subject="user-1", tenant="tenant-a", roles=frozenset({"viewer", "analyst"}), token_id="concurrency-test")

    def attempt() -> bool:
        try:
            quota.consume(principal, "risk-reports")
            return True
        except Exception as exc:
            if getattr(exc, "status_code", None) == 429:
                return False
            raise

    with ThreadPoolExecutor(max_workers=16) as pool:
        accepted = list(pool.map(lambda _: attempt(), range(100)))
    assert sum(accepted) == 7


def test_quota_is_enforced_per_tenant_subject() -> None:
    client = TestClient(create_app(secret=SECRET))
    client.app.state.quota = type(client.app.state.quota)(limit=2, window_s=60.0)
    headers = _headers()
    for _ in range(2):
        assert client.post("/v1/risk-reports", json={"portfolio": _portfolio()},
                           headers=headers).status_code == 201
    blocked = client.post("/v1/risk-reports", json={"portfolio": _portfolio()}, headers=headers)
    assert blocked.status_code == 429
    assert blocked.json()["error"]["code"] == "quota_exceeded"
    # Un autre locataire n'est pas affecté par le quota du premier.
    assert client.post("/v1/risk-reports", json={"portfolio": _portfolio()},
                       headers=_headers(tenant="tenant-b")).status_code == 201


# ---------------------------------------------------------------------------
# Scénarios
# ---------------------------------------------------------------------------
def test_correlation_stress_scenario(client: TestClient) -> None:
    response = client.post(
        "/v1/scenarios",
        json={"portfolio": _portfolio(), "scenario": {"kind": "correlation_stress", "delta": 0.5}},
        headers=_headers(),
    )
    assert response.status_code == 200
    body = response.json()
    assert body["formula_version"] == FORMULA_VERSION
    assert body["status"] == "validated"
    assert body["metrics"]["delta"] == 0.5
    matrix = body["metrics"]["correlation_stressed"]
    assert matrix[0][0] == pytest.approx(1.0)
    # (1-δ)·R + δ·s·sᵀ avec s = (+1, -1) : 0,5·0,25 + 0,5·(-1) = -0,375.
    # Le stress adverse aligne les jambes sur leurs signes, donc la couverture
    # A long / B short devient fortement corrélée négativement.
    assert matrix[0][1] == pytest.approx(-0.375)
    assert body["metrics"]["n_eff_signal_after_status"] in ("ok", "negative_dependence")


def test_extreme_stress_scenario(client: TestClient) -> None:
    response = client.post(
        "/v1/scenarios",
        json={"portfolio": _portfolio(), "scenario": {"kind": "extreme_stress"}},
        headers=_headers(),
    )
    assert response.status_code == 200
    metrics = response.json()["metrics"]
    assert metrics["model"] == "single_factor_extreme_dependence"
    assert sum(metrics["state_probabilities"]) == pytest.approx(1.0, abs=1e-10)
    assert metrics["var"] <= metrics["es"]
    assert metrics["n_states"] >= 1


def test_scenario_kind_shape_is_enforced(client: TestClient) -> None:
    response = client.post(
        "/v1/scenarios",
        json={"portfolio": _portfolio(), "scenario": {"kind": "correlation_stress"}},
        headers=_headers(),
    )
    assert response.status_code == 422
    response = client.post(
        "/v1/scenarios",
        json={"portfolio": _portfolio(),
              "scenario": {"kind": "extreme_stress", "delta": 0.3}},
        headers=_headers(),
    )
    assert response.status_code == 422


def test_correlation_stress_without_matrix_is_unavailable(client: TestClient) -> None:
    body = _portfolio(correlation=None)
    response = client.post(
        "/v1/scenarios",
        json={"portfolio": body, "scenario": {"kind": "correlation_stress", "delta": 0.5}},
        headers=_headers(),
    )
    assert response.status_code == 200
    assert response.json()["status"] == "unavailable"
    assert response.json()["warnings"]


# ---------------------------------------------------------------------------
# Marchés : aucune source autorisée -> unavailable explicite
# ---------------------------------------------------------------------------
@pytest.mark.parametrize("suffix", ["rules", "ambiguity", "liquidity"])
def test_market_routes_are_unavailable_without_licensed_source(
    client: TestClient, suffix: str
) -> None:
    response = client.get(f"/v1/markets/MKT_A/{suffix}", headers=_headers())
    assert response.status_code == 200
    body = response.json()
    assert body["data_quality"] == "unavailable"
    assert body["warnings"]
    assert "licence" in body["warnings"][0]


def _book(**overrides) -> BookSnapshot:
    """Carnet daté de maintenant : la fraîcheur est jugée par rapport à l'instant réel."""
    base = {
        "market_id": "MKT_A",
        "bids": [{"price": 0.60, "size": 100.0}, {"price": 0.58, "size": 200.0}],
        "asks": [{"price": 0.62, "size": 150.0}],
        "mid": 0.61,
        "observed_at": datetime.now(timezone.utc),
        "source": "authorized_feed",
        "fee_rate": 0.0,
    }
    base.update(overrides)
    return BookSnapshot(**base)


def test_liquidity_uses_core_with_injected_book(client: TestClient) -> None:
    client.app.state.book_provider = lambda market_id: _book(market_id=market_id)
    response = client.get("/v1/markets/MKT_A/liquidity?size=150", headers=_headers())
    assert response.status_code == 200
    body = response.json()
    assert body["data_quality"] == "ok"
    assert body["staleness"]["status"] == "fresh"
    metrics = body["metrics"]
    assert metrics["executable_quantity"] == pytest.approx(150.0)
    assert metrics["executable_fraction"] == pytest.approx(1.0)
    assert metrics["vwap_sell"] == pytest.approx((100 * 0.60 + 50 * 0.58) / 150)
    assert metrics["slippage"] == pytest.approx((0.61 - metrics["vwap_sell"]) / 0.61)
    assert metrics["depth_at_slippage"] == pytest.approx(300.0)
    assert metrics["flags"] == []


def test_liquidity_flags_partial_exit(client: TestClient) -> None:
    client.app.state.book_provider = lambda market_id: _book(
        market_id=market_id,
        bids=[{"price": 0.60, "size": 10.0}],
        asks=[{"price": 0.62, "size": 10.0}],
    )
    body = client.get("/v1/markets/MKT_A/liquidity?size=100", headers=_headers()).json()
    assert body["metrics"]["executable_quantity"] == pytest.approx(10.0)
    assert body["metrics"]["executable_fraction"] == pytest.approx(0.1)
    assert body["metrics"]["flags"] == ["exit_partial"]
    # 10 exécutables sur 200 demandés : sous le seuil des 10 %, donc très illiquide.
    body = client.get("/v1/markets/MKT_A/liquidity?size=200", headers=_headers()).json()
    assert body["metrics"]["executable_fraction"] == pytest.approx(0.05)
    assert body["metrics"]["flags"] == ["exit_partial", "exit_very_illiquid"]
    assert len(body["warnings"]) == 2


def test_liquidity_respects_max_slippage_band(client: TestClient) -> None:
    client.app.state.book_provider = lambda market_id: _book(
        market_id=market_id,
        bids=[{"price": 0.60, "size": 10.0}, {"price": 0.40, "size": 500.0}],
    )
    body = client.get(
        "/v1/markets/MKT_A/liquidity?size=100&max_slippage=0.05", headers=_headers()
    ).json()
    # Le niveau à 0,40 est hors bande (slippage 34 %), donc non exécutable.
    assert body["metrics"]["executable_quantity"] == pytest.approx(10.0)
    assert body["metrics"]["depth_at_slippage"] == pytest.approx(10.0)


def test_liquidity_crossed_book_is_not_a_number(client: TestClient) -> None:
    client.app.state.book_provider = lambda market_id: _book(
        market_id=market_id,
        bids=[{"price": 0.70, "size": 10.0}],
        asks=[{"price": 0.60, "size": 10.0}],
        mid=0.65,
    )
    body = client.get("/v1/markets/MKT_A/liquidity?size=10", headers=_headers()).json()
    assert body["data_quality"] == "crossed"
    assert body["metrics"] == {}
    assert "crossed" in body["warnings"][0]


def test_liquidity_stale_book_is_not_a_number(client: TestClient) -> None:
    client.app.state.book_provider = lambda market_id: _book(
        market_id=market_id,
        observed_at=datetime(2026, 12, 15, 8, 0, tzinfo=timezone.utc),
    )
    body = client.get("/v1/markets/MKT_A/liquidity?size=10", headers=_headers()).json()
    assert body["data_quality"] == "stale"
    assert body["metrics"] == {}


def test_liquidity_rejects_nonpositive_size(client: TestClient) -> None:
    assert client.get("/v1/markets/MKT_A/liquidity?size=0", headers=_headers()).status_code == 422


def test_market_providers_are_passed_through(client: TestClient) -> None:
    client.app.state.market_rules_provider = lambda market_id: {
        "as_of": AS_OF, "rules_version_id": "rv-7", "effective_rules_hash": "abc",
        "status": "ok",
    }
    body = client.get("/v1/markets/MKT_A/rules", headers=_headers()).json()
    assert body["rules_version_id"] == "rv-7"
    assert body["status"] == "ok"


# ---------------------------------------------------------------------------
# Garde-fous : lecture seule et délégation au noyau
# ---------------------------------------------------------------------------
API_DIR = Path(__file__).resolve().parents[2] / "api"
FORBIDDEN_IMPORT_ROOTS = {"web3", "eth_account", "boto3", "requests", "httpx", "psycopg"}
FORBIDDEN_CALL_NAMES = {
    "sign_transaction", "sign_message", "sign_typed_data", "send_transaction",
    "send_raw_transaction", "place_order", "create_order", "submit_order",
    "deposit", "withdraw", "transfer", "execute_trade",
}


def test_no_order_or_write_route_exists(client: TestClient) -> None:
    allowed_writes = {"/v1/risk-reports", "/v1/scenarios"}
    for route in create_app(secret=SECRET).routes:
        methods = getattr(route, "methods", None) or set()
        if not methods:
            continue
        path = route.path
        if path.startswith(("/docs", "/redoc", "/openapi")):
            continue
        assert path.startswith("/v1/"), path
        for method in methods - {"GET", "HEAD"}:
            assert method == "POST" and path in allowed_writes, f"{method} {path} non autorisé"
    forbidden = [
        route.path for route in client.app.routes
        if any(k in route.path.lower() for k in
               ("order", "trade", "deposit", "withdraw", "sign", "wallet", "tx"))
    ]
    assert forbidden == []


def test_api_modules_do_not_import_trading_or_signing_stacks() -> None:
    violations: list[str] = []
    for path in sorted(API_DIR.rglob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    if alias.name.split(".")[0] in FORBIDDEN_IMPORT_ROOTS:
                        violations.append(f"{path.name}:{node.lineno} import {alias.name}")
            elif isinstance(node, ast.ImportFrom):
                if (node.module or "").split(".")[0] in FORBIDDEN_IMPORT_ROOTS:
                    violations.append(f"{path.name}:{node.lineno} from {node.module}")
            elif isinstance(node, ast.Call):
                func = node.func
                name = getattr(func, "id", None) or getattr(func, "attr", None) or ""
                if name in FORBIDDEN_CALL_NAMES:
                    violations.append(f"{path.name}:{node.lineno} appel {name}")
    assert violations == [], "Écriture/ordre détecté dans l'API:\n" + "\n".join(violations)


def test_api_delegates_metrics_to_core() -> None:
    """Les métriques publiées proviennent du noyau, pas d'un recalcul local."""
    source = (API_DIR / "app.py").read_text(encoding="utf-8")
    for symbol in ("portfolio_es_bounds", "n_equiv", "n_eff_signal",
                   "stress_correlation", "extreme_stress_table", "var_es",
                   "liquidation_value", "book_status", "depth_at_slippage"):
        assert symbol in source, f"{symbol} non délégué au noyau"
    for duplicated in ("linprog", "def var_es", "def n_equiv", "def portfolio_es_bounds"):
        assert duplicated not in source, f"{duplicated} dupliqué dans l'API"


def test_core_architecture_guards_still_hold() -> None:
    from tests.architecture.test_architecture import (
        test_formulas_do_not_call_io_or_signing_primitives,
        test_formulas_have_no_io_network_database_or_llm_imports,
        test_package_declares_runtime_and_test_dependencies,
    )

    test_formulas_have_no_io_network_database_or_llm_imports()
    test_formulas_do_not_call_io_or_signing_primitives()
    test_package_declares_runtime_and_test_dependencies()
