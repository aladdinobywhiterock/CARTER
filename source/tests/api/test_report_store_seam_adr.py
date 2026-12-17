"""Couture d'injection du magasin de rapports et refus du repli mémoire en prod."""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from api.app import create_app
from api.auth import issue_token

SECRET = "t" * 48
AS_OF = "2026-12-15T10:00:00+00:00"
OBSERVED = "2026-12-15T09:59:30+00:00"


def _headers() -> dict[str, str]:
    return {"Authorization": f"Bearer {issue_token(SECRET, 'user-1', 'tenant-a', ['viewer'])}"}


def _portfolio() -> dict:
    return {
        "as_of": AS_OF, "horizon": "1d", "alpha": 0.95, "combo_rule": "unknown",
        "markets": [{
            "market_id": "MKT_A", "p_yes": 0.60, "observed_at": OBSERVED,
            "source": "user_import", "quality": "ok",
        }],
        "legs": [{"market_id": "MKT_A", "side": 1, "quantity": 10.0, "unit_cost": 0.5}],
        "constraints": [], "combos": [], "correlation": None,
    }


class _RecordingStore:
    def __init__(self) -> None:
        self.puts = 0
        self.reads = 0

    def put(self, principal, report, audit):
        self.puts += 1
        return None

    def get(self, report_id, principal):
        self.reads += 1
        raise AssertionError("le magasin injecté aurait dû être consulté")


def test_injected_store_receives_writes() -> None:
    store = _RecordingStore()
    client = TestClient(create_app(secret=SECRET, report_store=store))
    response = client.post(
        "/v1/risk-reports", json={"portfolio": _portfolio()}, headers=_headers()
    )
    assert response.status_code == 201, response.text
    assert store.puts == 1


def test_injected_store_is_used_for_reads() -> None:
    store = _RecordingStore()
    client = TestClient(create_app(secret=SECRET, report_store=store))
    report_id = client.post(
        "/v1/risk-reports", json={"portfolio": _portfolio()}, headers=_headers()
    ).json()["report_id"]
    with pytest.raises(AssertionError):
        client.get(f"/v1/risk-reports/{report_id}", headers=_headers())
    assert store.reads == 1


def test_default_store_is_memory_without_dsn(monkeypatch):
    from api import app as app_module

    monkeypatch.delenv("POLYRISK_REPORT_STORE_DSN", raising=False)
    monkeypatch.delenv("POLYRISK_ENV", raising=False)
    assert type(app_module._default_store()).__name__ == "ReportStore"


def test_production_refuses_missing_postgres_configuration(monkeypatch):
    from api import app as app_module

    monkeypatch.delenv("POLYRISK_REPORT_STORE_DSN", raising=False)
    monkeypatch.setenv("POLYRISK_ENV", "production")
    with pytest.raises(RuntimeError, match="POLYRISK_REPORT_STORE_DSN"):
        app_module.create_app(secret=SECRET)


def test_configured_dsn_that_yields_no_store_never_falls_back_to_memory(monkeypatch):
    from api import app as app_module

    monkeypatch.setenv("POLYRISK_REPORT_STORE_DSN", "host=unused")
    monkeypatch.delenv("POLYRISK_ENV", raising=False)
    monkeypatch.setitem(
        __import__("sys").modules, "adapters.report_store",
        type("M", (), {"store_from_env": staticmethod(lambda: None)}),
    )
    with pytest.raises(RuntimeError, match="n'a pas pu être construit"):
        app_module._default_store()


def test_shutdown_closes_the_report_store(monkeypatch):
    from api import app as app_module

    class _Closable:
        closed = False

        def close(self):
            self.closed = True

    store = _Closable()
    monkeypatch.delenv("POLYRISK_REPORT_STORE_DSN", raising=False)
    with TestClient(create_app(secret=SECRET, report_store=store)):
        pass
    assert store.closed is True
