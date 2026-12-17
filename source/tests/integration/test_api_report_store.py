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


def _dsn(cluster, database: str, user: str = "tester") -> str:
    if os.name == "nt":
        return make_conninfo(host="127.0.0.1", port=str(cluster.port), user=user,
                             dbname=database, sslmode="disable")
    return make_conninfo(host=cluster.dir, user=user, dbname=database)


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


def _grant_connector(db, role: str = "tester"):
    """Le compte de connexion endosse les deux rôles NOLOGIN."""
    db.sql(f"GRANT polyrisk_identity_resolver, polyrisk_report_store TO {role};")


def _register_principal(db, role: str, tenant_id: str, subject_id: str):
    """Lie le rôle de connexion (`session_user`) à une identité (migration 0066)."""
    db.sql(
        "INSERT INTO private.api_db_principal (role_name, tenant_id, subject_id) "
        f"VALUES ('{role}','{tenant_id}','{subject_id}') "
        "ON CONFLICT (role_name) DO UPDATE SET tenant_id = EXCLUDED.tenant_id, "
        "subject_id = EXCLUDED.subject_id, revoked_at = NULL;"
    )


def _second_identity(db, *, tenant: str = TENANT_A, subject: str = USER_B,
                     suffix: str = "b"):
    """Crée un rôle de connexion distinct lié à une autre identité du registre."""
    tenant_id, subject_id = _seed_identity(db, tenant=tenant, subject=subject)
    role = f"api_{suffix}_{db.name}"
    db.sql(f"CREATE ROLE {role} LOGIN;")
    _grant_connector(db, role)
    _register_principal(db, role, tenant_id, subject_id)
    return role, tenant_id, subject_id


def _store(db):
    _grant_connector(db)
    return PostgresReportStore(_dsn(db.cluster, db.name))


def _ready(db):
    tenant_id, subject_id = _seed_identity(db)
    _seed_environment(db)
    _register_principal(db, "tester", tenant_id, subject_id)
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
    client = TestClient(create_app(secret=SECRET, report_store=store))
    created = client.post(
        "/v1/risk-reports", json={"portfolio": _portfolio()}, headers=_headers()
    ).json()

    # Un locataire B légitime (rôle de connexion lié à B) ne voit pas le
    # rapport de A : 404, comme un autre sujet du même locataire.
    role_tb, _, _ = _second_identity(db, tenant="tenant-b", subject=USER_A, suffix="tb")
    role_ub, _, _ = _second_identity(db, subject=USER_B, suffix="ub")
    other_tenant = TestClient(
        create_app(secret=SECRET, report_store=PostgresReportStore(
            _dsn(db.cluster, db.name, user=role_tb)))
    )
    other_subject = TestClient(
        create_app(secret=SECRET, report_store=PostgresReportStore(
            _dsn(db.cluster, db.name, user=role_ub)))
    )
    for peer, headers in (
        (other_tenant, _headers(tenant="tenant-b")),
        (other_subject, _headers(subject=USER_B)),
    ):
        assert peer.get(
            f"/v1/risk-reports/{created['report_id']}", headers=headers
        ).status_code == 404
        assert peer.get(
            f"/v1/audit/{created['score_id']}", headers=headers
        ).status_code == 404

    # Présenter le JWT d'un autre locataire/sujet sur la connexion liée à A
    # est refusé : le jeton ne désigne pas l'identité de `session_user`.
    for headers in (_headers(subject=USER_B), _headers(tenant="tenant-b")):
        response = client.get(
            f"/v1/risk-reports/{created['report_id']}", headers=headers
        )
        assert response.status_code == 403
        assert response.json()["error"]["code"] == "identity_not_registered"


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

    # Le compte lié à l'identité propriétaire voit son rapport via la RLS.
    dsn = _dsn(db.cluster, db.name)
    with psycopg.connect(dsn) as conn:
        conn.execute("SET LOCAL ROLE polyrisk_report_store")
        assert conn.execute("SELECT count(*) FROM private.risk_report").fetchone()[0] == 1
    # Un compte de connexion sans principal enregistré ne voit rien, même avec
    # les rôles accordés : le contexte vient de `session_user`, pas d'un GUC.
    probe_role = f"probe_{db.name}"
    db.sql(f"CREATE ROLE {probe_role} LOGIN;")
    _grant_connector(db, probe_role)
    with psycopg.connect(_dsn(db.cluster, db.name, user=probe_role)) as conn:
        conn.execute("SET LOCAL ROLE polyrisk_report_store")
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


# -- SEC-02 (migration 0066) : le contexte RLS vient de session_user -------------

def _two_identities(db):
    store_a, tenant_a, subject_a = _ready(db)
    role_b, tenant_b, subject_b = _second_identity(db, suffix="adv")
    store_b = PostgresReportStore(_dsn(db.cluster, db.name, user=role_b))
    client_a = TestClient(create_app(secret=SECRET, report_store=store_a))
    client_b = TestClient(create_app(secret=SECRET, report_store=store_b))
    report_a = client_a.post(
        "/v1/risk-reports", json={"portfolio": _portfolio()}, headers=_headers()
    )
    report_b = client_b.post(
        "/v1/risk-reports", json={"portfolio": _portfolio()},
        headers=_headers(subject=USER_B),
    )
    assert report_a.status_code == 201, report_a.text
    assert report_b.status_code == 201, report_b.text
    return (store_a, client_a, report_a.json(), tenant_a, subject_a,
            store_b, client_b, report_b.json(), tenant_b, subject_b)


def test_forged_gucs_do_not_change_report_store_context(db):
    """Un service compromis peut poser les GUC, pas changer son identité."""
    (_sa, _ca, report_a, _ta, subject_a, _sb, _cb, report_b,
     tenant_b, subject_b) = _two_identities(db)
    assert report_a["report_id"] != report_b["report_id"]
    with psycopg.connect(_dsn(db.cluster, db.name)) as conn:
        with conn.transaction():
            conn.execute("SELECT set_config('polyrisk.tenant_id', %s, true)", (tenant_b,))
            conn.execute("SELECT set_config('polyrisk.subject_id', %s, true)", (subject_b,))
            conn.execute("SET LOCAL ROLE polyrisk_report_store")
            # Le contexte forgé (celui de B) est ignoré : la policy lit session_user.
            assert conn.execute(
                "SELECT private.current_db_subject()::text"
            ).fetchone()[0] == subject_a
            rows = [str(row[0]) for row in conn.execute(
                "SELECT id FROM private.risk_report"
            ).fetchall()]
            assert rows == [report_a["report_id"]]
            assert conn.execute(
                "SELECT count(*) FROM private.risk_report WHERE id = %s",
                (report_b["report_id"],),
            ).fetchone()[0] == 0
    # Les policies de stockage ne référencent plus les GUC.
    catalog = db.sql(
        "SELECT coalesce(qual, '') || ' ' || coalesce(with_check, '') FROM pg_policies "
        "WHERE schemaname='private' AND policyname LIKE 'report_store_%';"
    )
    assert "current_db_subject" in catalog and "current_db_tenant" in catalog
    assert "current_subject()" not in catalog and "current_tenant()" not in catalog


def test_pooled_connection_reuse_cannot_carry_a_forged_identity(db):
    """Une connexion réutilisée avec des GUC hérités reste liée à son session_user."""
    (store_a, client_a, report_a, _ta, subject_a, _sb, _cb, report_b,
     tenant_b, subject_b) = _two_identities(db)
    with store_a._pool.connection() as conn:
        pid = conn.info.backend_pid
        conn.execute("SELECT set_config('polyrisk.tenant_id', %s, false)", (tenant_b,))
        conn.execute("SELECT set_config('polyrisk.subject_id', %s, false)", (subject_b,))
        conn.commit()
    # La requête suivante réutilise la même connexion physique du pool.
    with store_a._pool.connection() as conn:
        assert conn.info.backend_pid == pid
        assert conn.execute(
            "SELECT current_setting('polyrisk.subject_id', true) AS v"
        ).fetchone()["v"] == subject_b
        conn.rollback()
    response = client_a.get(
        f"/v1/risk-reports/{report_b['report_id']}", headers=_headers()
    )
    assert response.status_code == 404
    response = client_a.get(
        f"/v1/risk-reports/{report_a['report_id']}", headers=_headers()
    )
    assert response.status_code == 200
    assert response.json()["report_id"] == report_a["report_id"]


def test_revoked_principal_or_expired_retention_is_refused(db):
    store, _tenant_id, subject_id = _ready(db)
    client = TestClient(create_app(secret=SECRET, report_store=store))
    created = client.post(
        "/v1/risk-reports", json={"portfolio": _portfolio()}, headers=_headers()
    )
    assert created.status_code == 201
    report_id = created.json()["report_id"]
    assert client.get(f"/v1/risk-reports/{report_id}", headers=_headers()).status_code == 200

    db.sql("UPDATE private.api_db_principal SET revoked_at = now() WHERE role_name = 'tester';")
    for response in (
        client.get(f"/v1/risk-reports/{report_id}", headers=_headers()),
        client.post("/v1/risk-reports", json={"portfolio": _portfolio()}, headers=_headers()),
    ):
        assert response.status_code == 403
        assert response.json()["error"]["code"] == "identity_not_registered"

    db.sql("UPDATE private.api_db_principal SET revoked_at = NULL WHERE role_name = 'tester';")
    db.sql(
        "UPDATE private.subject SET retention_until = now() - interval '1 second' "
        f"WHERE id = '{subject_id}';"
    )
    response = client.get(f"/v1/risk-reports/{report_id}", headers=_headers())
    assert response.status_code == 403
    assert response.json()["error"]["code"] == "identity_not_registered"


def test_compromised_service_roles_cannot_read_registry_or_bind_identity(db):
    _ready(db)
    for role in ("polyrisk_report_store", "polyrisk_identity_resolver"):
        for table in ("private.tenant", "private.tenant_subject", "private.subject",
                      "private.api_db_principal"):
            db.fails(f"SET ROLE {role}; SELECT 1 FROM {table};", "permission denied")
    # Le résolveur ne peut plus appeler l'ancien résolveur non lié à session_user.
    db.fails(
        "SET ROLE polyrisk_identity_resolver; "
        "SELECT * FROM private.resolve_api_identity('polyrisk-api','tenant-a','user-1');",
        "permission denied",
    )
    assert db.one(
        "SELECT has_function_privilege('polyrisk_identity_resolver', "
        "'private.resolve_api_identity(text,text,text)', 'EXECUTE');"
    ) == "f"
    assert db.one(
        "SELECT has_function_privilege('polyrisk_report_store', "
        "'private.resolve_api_identity_for_session(text,text,text)', 'EXECUTE');"
    ) == "f"
    # Le nouveau résolveur n'accepte que le couple lié au rôle de connexion.
    assert db.one(
        "SET ROLE polyrisk_identity_resolver; SELECT count(*) FROM "
        "private.resolve_api_identity_for_session('polyrisk-api','tenant-a','user-1');"
    ) == "1"
    assert db.one(
        "SET ROLE polyrisk_identity_resolver; SELECT count(*) FROM "
        "private.resolve_api_identity_for_session('polyrisk-api','tenant-b','user-2');"
    ) == "0"


def test_app_role_without_principal_is_refused_even_with_grants(db):
    tenant_id, subject_id = _seed_identity(db)
    _seed_environment(db)
    _store(db)
    probe = f"probe_{db.name}"
    db.sql(f"CREATE ROLE {probe} LOGIN;")
    _grant_connector(db, probe)
    client = TestClient(
        create_app(secret=SECRET, report_store=PostgresReportStore(
            _dsn(db.cluster, db.name, user=probe)))
    )
    response = client.post(
        "/v1/risk-reports", json={"portfolio": _portfolio()}, headers=_headers()
    )
    assert response.status_code == 403
    assert response.json()["error"]["code"] == "identity_not_registered"
    assert db.one("SELECT count(*) FROM private.risk_report;") == "0"
