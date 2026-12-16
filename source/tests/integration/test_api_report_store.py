"""Persistance PostgreSQL des rapports API v1 — contrat ADR-0001 (migration 0065).

Les tests parlent à un vrai PostgreSQL 16. Deux instances applicatives distinctes
partagent la base comme deux workers. L'identité est résolue par le registre
tenant/sujet (migration 0064) ; l'environnement par empreinte exacte dans
``market.compute_env``. Aucune conversion de chaîne JWT en UUID.
"""
from __future__ import annotations

import os
import threading
from datetime import datetime
from pathlib import Path

import psycopg
import pytest
from fastapi.testclient import TestClient
from psycopg.conninfo import make_conninfo

from adapters.report_store import PostgresReportStore, environment_fingerprint
from api.app import create_app
from api.auth import issue_token

ROOT = Path(__file__).resolve().parents[2]
SECRET = "t" * 48
AS_OF = "2026-12-15T10:00:00+00:00"
OBSERVED = "2026-12-15T09:59:30+00:00"
TENANT_A = "tenant-a"
USER_A = "user-1"
USER_B = "user-2"


def _headers(tenant: str = TENANT_A, subject: str = USER_A) -> dict[str, str]:
    token = issue_token(SECRET, subject, tenant, ["viewer", "analyst"])
    return {"Authorization": f"Bearer {token}"}


def _portfolio() -> dict:
    return {
        "as_of": AS_OF,
        "horizon": "1d",
        "alpha": 0.95,
        "combo_rule": "unknown",
        "markets": [{
            "market_id": "MKT_A", "p_yes": 0.60, "observed_at": OBSERVED,
            "source": "user_import", "quality": "ok",
            "source_snapshot_id": "snap-a",
        }],
        "legs": [{"market_id": "MKT_A", "side": 1, "quantity": 10.0, "unit_cost": 0.5}],
        "constraints": [], "combos": [], "correlation": None,
    }


def _dsn(cluster, database: str) -> str:
    if os.name == "nt":
        return make_conninfo(host="127.0.0.1", port=str(cluster.port), user="tester",
                             dbname=database, sslmode="disable")
    return make_conninfo(host=cluster.dir, user="tester", dbname=database)


def _seed_identity(db, *, tenant=TENANT_A, subject=USER_A, issuer="polyrisk-api"):
    """Crée (si besoin) tenant + sujet + liaison, et l'environnement de calcul exact."""
    db.sql("CREATE EXTENSION IF NOT EXISTS pgcrypto;")
    tenant_id = db.one(
        "INSERT INTO private.tenant (issuer, external_tenant) VALUES "
        f"('{issuer}','{tenant}') ON CONFLICT (issuer, external_tenant) "
        "DO UPDATE SET issuer = EXCLUDED.issuer RETURNING id;"
    )
    subject_id = db.one(
        "INSERT INTO private.subject (hmac_key_id, cipher_key_id, retention_until) "
        "VALUES ('hk','ck', now() + interval '1 year') RETURNING id;"
    )
    db.sql(
        "INSERT INTO private.tenant_subject (tenant_id, subject_id, issuer_subject) "
        f"VALUES ('{tenant_id}','{subject_id}','{subject}') "
        "ON CONFLICT (tenant_id, issuer_subject) DO NOTHING;"
    )
    return tenant_id, subject_id


def _seed_environment(db):
    env_hash, fields = environment_fingerprint()
    db.sql(
        "INSERT INTO market.compute_env (env_hash, code_commit, dependency_lock_hash, "
        "python_version, numpy_version, scipy_version, blas_lapack_info, rng_algorithm) "
        f"VALUES ('{env_hash}','{fields['code_commit']}','{fields['dependency_lock_hash']}',"
        f"'{fields['python_version']}','{fields['numpy_version']}','{fields['scipy_version']}',"
        f"'{fields['blas_lapack_info']}'::jsonb,'{fields['rng_algorithm']}');"
    )
    return env_hash


def _grant_connector(db):
    """Le compte de connexion `tester` endosse les deux rôles NOLOGIN."""
    db.sql("GRANT polyrisk_identity_resolver, polyrisk_report_store TO tester;")


def _store(db):
    _grant_connector(db)
    return PostgresReportStore(_dsn(db.cluster, db.name))


def _ready(db):
    tenant_id, subject_id = _seed_identity(db)
    _seed_environment(db)
    return _store(db), tenant_id, subject_id


def test_report_is_persisted_with_identity_and_environment(db):
    store, tenant_id, subject_id = _ready(db)
    client = TestClient(create_app(secret=SECRET, report_store=store))
    created = client.post(
        "/v1/risk-reports", json={"portfolio": _portfolio()}, headers=_headers()
    )
    assert created.status_code == 201, created.text
    body = created.json()
    # L'identifiant est l'UUID PostgreSQL, pas un identifiant dérivé.
    assert len(body["report_id"]) == 36
    assert db.one(
        "SELECT count(*) FROM private.risk_report WHERE id = "
        f"'{body['report_id']}' AND tenant_id = '{tenant_id}'"
        f" AND subject_id = '{subject_id}';"
    ) == "1"
    assert db.one("SELECT count(*) FROM private.risk_report_provenance;") == "1"
    assert db.one("SELECT count(*) FROM private.report_input;") == "1"
    # `results` porte le même report_id que la colonne id (source unique).
    assert db.one(
        "SELECT results->>'report_id' FROM private.risk_report WHERE id = "
        f"'{body['report_id']}';"
    ) == body["report_id"]


def test_report_survives_a_new_application_instance(db):
    store, _, _ = _ready(db)
    first = TestClient(create_app(secret=SECRET, report_store=store))
    created = first.post(
        "/v1/risk-reports", json={"portfolio": _portfolio()}, headers=_headers()
    ).json()
    second = TestClient(create_app(secret=SECRET, report_store=_store(db)))
    reloaded = second.get(
        f"/v1/risk-reports/{created['report_id']}", headers=_headers()
    )
    assert reloaded.status_code == 200
    assert reloaded.json()["metrics"] == created["metrics"]
    assert reloaded.json()["environment_id"] == created["environment_id"]
    audit = second.get(f"/v1/audit/{created['score_id']}", headers=_headers())
    assert audit.status_code == 200
    assert audit.json()["data_snapshot_manifest"][0]["market_id"] == "MKT_A"


def test_two_workers_deduplicate_by_database_index(db):
    store, _, _ = _ready(db)
    worker_a = TestClient(create_app(secret=SECRET, report_store=store))
    worker_b = TestClient(create_app(secret=SECRET, report_store=_store(db)))
    first = worker_a.post("/v1/risk-reports", json={"portfolio": _portfolio()}, headers=_headers())
    second = worker_b.post("/v1/risk-reports", json={"portfolio": _portfolio()}, headers=_headers())
    assert first.status_code == second.status_code == 201
    assert first.json()["report_id"] == second.json()["report_id"]
    assert db.one("SELECT count(*) FROM private.risk_report;") == "1"
    assert db.one("SELECT count(*) FROM private.risk_report_provenance;") == "1"


def test_concurrent_workers_create_exactly_one_report(db):
    """Course réelle (barrière + deux threads), pas deux appels séquentiels."""
    store, _, _ = _ready(db)
    dsn = _dsn(db.cluster, db.name)
    barrier = threading.Barrier(2)
    results: list[tuple[int, str]] = []
    lock = threading.Lock()

    def worker() -> None:
        client = TestClient(create_app(secret=SECRET, report_store=PostgresReportStore(dsn)))
        barrier.wait(timeout=20)
        response = client.post(
            "/v1/risk-reports", json={"portfolio": _portfolio()}, headers=_headers()
        )
        payload = response.json()
        with lock:
            results.append((response.status_code, payload.get("report_id", "")))

    threads = [threading.Thread(target=worker) for _ in range(2)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=120)
    assert len(results) == 2
    assert all(status == 201 for status, _ in results), results
    assert len({report_id for _, report_id in results}) == 1
    assert db.one("SELECT count(*) FROM private.risk_report;") == "1"
    assert db.one("SELECT count(*) FROM private.risk_report_provenance;") == "1"


def test_non_uuid_report_id_is_not_found_not_500(db):
    store, _, _ = _ready(db)
    client = TestClient(create_app(secret=SECRET, report_store=store),
                        raise_server_exceptions=False)
    response = client.get("/v1/risk-reports/rr_inexistant", headers=_headers())
    assert response.status_code == 404
    assert response.json()["error"]["code"] == "report_not_found"
    # Un UUID valide mais inconnu reste 404.
    response = client.get(
        "/v1/risk-reports/00000000-0000-0000-0000-000000000000", headers=_headers()
    )
    assert response.status_code == 404


def test_unknown_score_reports_score_not_found_like_memory_store(db):
    store, _, _ = _ready(db)
    client = TestClient(create_app(secret=SECRET, report_store=store))
    response = client.get("/v1/audit/deadbeef", headers=_headers())
    assert response.status_code == 404
    assert response.json()["error"]["code"] == "score_not_found"


def test_tampered_environment_row_is_refused(db, monkeypatch):
    """Une ligne compute_env dont les colonnes ne correspondent pas au hash est refusée."""
    store, _, _ = _ready(db)
    from adapters import report_store as module

    env_hash, fields = environment_fingerprint()
    tampered = dict(fields)
    tampered["dependency_lock_hash"] = "tampered-lock"
    monkeypatch.setattr(module, "environment_fingerprint", lambda: (env_hash, tampered))
    client = TestClient(create_app(secret=SECRET, report_store=store))
    response = client.post(
        "/v1/risk-reports", json={"portfolio": _portfolio()}, headers=_headers()
    )
    assert response.status_code == 503
    assert response.json()["error"]["code"] == "environment_unregistered"
    assert db.one("SELECT count(*) FROM private.risk_report;") == "0"


def test_cross_tenant_and_cross_subject_access_returns_404(db):
    store, _, _ = _ready(db)
    _seed_identity(db, tenant="tenant-b")
    _seed_identity(db, subject=USER_B)
    client = TestClient(create_app(secret=SECRET, report_store=store))
    created = client.post(
        "/v1/risk-reports", json={"portfolio": _portfolio()}, headers=_headers()
    ).json()

    for headers in (_headers(subject=USER_B), _headers(tenant="tenant-b")):
        assert client.get(
            f"/v1/risk-reports/{created['report_id']}", headers=headers
        ).status_code == 404
        assert client.get(
            f"/v1/audit/{created['score_id']}", headers=headers
        ).status_code == 404


def test_unregistered_identity_is_refused(db):
    store, _, _ = _ready(db)
    client = TestClient(create_app(secret=SECRET, report_store=store))
    response = client.post(
        "/v1/risk-reports", json={"portfolio": _portfolio()},
        headers=_headers(subject="ghost-user"),
    )
    assert response.status_code == 403
    assert response.json()["error"]["code"] == "identity_not_registered"


def test_unregistered_environment_fails_closed(db):
    store, _, _ = _ready(db)
    client = TestClient(create_app(secret=SECRET, report_store=store))
    # Un environnement différent (commit) n'a pas de ligne compute_env.
    previous = os.environ.get("POLYRISK_CODE_COMMIT")
    os.environ["POLYRISK_CODE_COMMIT"] = "deadbeef-other"
    try:
        response = client.post(
            "/v1/risk-reports", json={"portfolio": _portfolio()}, headers=_headers()
        )
    finally:
        if previous is None:
            os.environ.pop("POLYRISK_CODE_COMMIT", None)
        else:
            os.environ["POLYRISK_CODE_COMMIT"] = previous
    assert response.status_code == 503
    assert response.json()["error"]["code"] == "environment_unregistered"
    assert db.one("SELECT count(*) FROM private.risk_report;") == "0"


def test_provenance_failure_rolls_back_report(db):
    store, _, _ = _ready(db)
    # Une panne de provenance forcée (trigger de test) : le rapport ne doit pas
    # rester seul en base (transaction atomique — ADR-0001 §4).
    db.sql(
        "CREATE FUNCTION public.fail_provenance() RETURNS trigger LANGUAGE plpgsql AS "
        "$$ BEGIN RAISE EXCEPTION 'provenance en panne'; END $$;"
        "CREATE TRIGGER fail_provenance BEFORE INSERT ON private.risk_report_provenance "
        "FOR EACH ROW EXECUTE FUNCTION public.fail_provenance();"
    )
    try:
        client = TestClient(
            create_app(secret=SECRET, report_store=store),
            raise_server_exceptions=False,
        )
        response = client.post(
            "/v1/risk-reports", json={"portfolio": _portfolio()}, headers=_headers()
        )
    finally:
        db.sql(
            "DROP TRIGGER fail_provenance ON private.risk_report_provenance;"
            "DROP FUNCTION public.fail_provenance();"
        )
    assert response.status_code == 500
    assert db.one("SELECT count(*) FROM private.risk_report;") == "0"
    assert db.one("SELECT count(*) FROM private.risk_report_provenance;") == "0"


def test_report_is_append_only_and_roles_cannot_bypass_rls(db):
    store, _, _ = _ready(db)
    client = TestClient(create_app(secret=SECRET, report_store=store))
    created = client.post(
        "/v1/risk-reports", json={"portfolio": _portfolio()}, headers=_headers()
    ).json()
    db.fails("UPDATE private.risk_report SET results='{}';", "immuable")
    db.fails("DELETE FROM private.risk_report;", "suppression refusée")

    dsn = _dsn(db.cluster, db.name)
    with psycopg.connect(dsn) as conn:
        conn.execute("SET LOCAL ROLE polyrisk_report_store")
        # Sans contexte de session, la RLS ne montre rien.
        assert conn.execute("SELECT count(*) FROM private.risk_report").fetchone()[0] == 0
    assert db.one(
        "SELECT has_table_privilege('polyrisk_report_store','private.tenant','SELECT');"
    ) == "f"
    assert db.one(
        "SELECT has_table_privilege('polyrisk_report_store','private.risk_report','UPDATE');"
    ) == "f"
    assert db.one(
        "SELECT has_table_privilege('polyrisk_report_store','private.risk_report','DELETE');"
    ) == "f"


def test_status_mapping_never_upgrades_stale_to_validated(db):
    store, _, _ = _ready(db)
    # Marché périmé : statut API 'stale', qualité en base 'unvalidated'.
    stale = _portfolio()
    stale["as_of"] = "2026-12-15T12:00:00+00:00"
    client = TestClient(create_app(secret=SECRET, report_store=store))
    response = client.post(
        "/v1/risk-reports", json={"portfolio": stale}, headers=_headers()
    )
    assert response.status_code == 201
    body = response.json()
    assert body["status"] == "stale"
    assert db.one(
        "SELECT quality_status FROM private.risk_report WHERE id = "
        f"'{body['report_id']}';"
    ) == "unvalidated"
