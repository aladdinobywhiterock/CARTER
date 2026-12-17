"""DB-05 : stockage WORM (S3 Object Lock COMPLIANCE) et chaîne de preuve.

PostgreSQL 16 réel. Vérifie que :
- seul le mode COMPLIANCE est accepté et la rétention ne peut être écourtée ;
- une entrée verrouillée ne peut être ni modifiée ni supprimée avant échéance ;
- la chaîne de preuve est calculée en base et détecte toute altération ;
- un rôle compromis ne voit / n'insère que les entrées de son identité.
"""
from __future__ import annotations

import os
from pathlib import Path

import psycopg
import pytest
from fastapi.testclient import TestClient
from psycopg.conninfo import make_conninfo

from adapters.report_store import PostgresReportStore
from api.app import create_app
from api.auth import issue_token

ROOT = Path(__file__).resolve().parents[2]
SECRET = "w" * 48
AS_OF = "2026-12-15T10:00:00+00:00"
OBSERVED = "2026-12-15T09:59:30+00:00"


def _headers(subject: str = "user-1", tenant: str = "tenant-a") -> dict[str, str]:
    token = issue_token(SECRET, subject, tenant, ["viewer", "analyst"])
    return {"Authorization": f"Bearer {token}"}


def _portfolio() -> dict:
    return {
        "as_of": AS_OF, "horizon": "1d", "alpha": 0.95, "combo_rule": "unknown",
        "markets": [{
            "market_id": "MKT_A", "p_yes": 0.60, "observed_at": OBSERVED,
            "source": "user_import", "quality": "ok", "source_snapshot_id": "snap-a",
        }],
        "legs": [{"market_id": "MKT_A", "side": 1, "quantity": 10.0, "unit_cost": 0.5}],
        "constraints": [], "combos": [], "correlation": None,
    }


def _dsn(cluster, database: str, user: str = "tester") -> str:
    if os.name == "nt":
        return make_conninfo(host="127.0.0.1", port=str(cluster.port), user=user,
                             dbname=database, sslmode="disable")
    return make_conninfo(host=cluster.dir, user=user, dbname=database)


def _seed_identity(db, *, tenant: str, subject: str):
    db.sql("CREATE EXTENSION IF NOT EXISTS pgcrypto;")
    tenant_id = db.one(
        "INSERT INTO private.tenant (issuer, external_tenant) VALUES "
        f"('polyrisk-api','{tenant}') ON CONFLICT (issuer, external_tenant) "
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


def _register(db, role: str, tenant_id: str, subject_id: str) -> None:
    db.sql(f"GRANT polyrisk_identity_resolver, polyrisk_report_store TO {role};")
    db.sql(
        "INSERT INTO private.api_db_principal (role_name, tenant_id, subject_id) "
        f"VALUES ('{role}','{tenant_id}','{subject_id}') "
        "ON CONFLICT (role_name) DO UPDATE SET tenant_id = EXCLUDED.tenant_id, "
        "subject_id = EXCLUDED.subject_id, revoked_at = NULL;"
    )


def _seed_env(db) -> None:
    from adapters.report_store import environment_fingerprint

    env_hash, fields = environment_fingerprint()
    db.sql(
        "INSERT INTO market.compute_env (env_hash, code_commit, dependency_lock_hash, "
        "python_version, numpy_version, scipy_version, blas_lapack_info, rng_algorithm) "
        f"VALUES ('{env_hash}','{fields['code_commit']}','{fields['dependency_lock_hash']}',"
        f"'{fields['python_version']}','{fields['numpy_version']}','{fields['scipy_version']}',"
        f"'{fields['blas_lapack_info']}'::jsonb,'{fields['rng_algorithm']}');"
    )


def _ready(db):
    tenant_id, subject_id = _seed_identity(db, tenant="tenant-a", subject="user-1")
    _seed_env(db)
    _register(db, "tester", tenant_id, subject_id)
    return tenant_id, subject_id


def _create_report(db) -> str:
    store = PostgresReportStore(_dsn(db.cluster, db.name))
    client = TestClient(create_app(secret=SECRET, report_store=store))
    created = client.post(
        "/v1/risk-reports", json={"portfolio": _portfolio()}, headers=_headers()
    )
    assert created.status_code == 201, created.text
    return created.json()["report_id"]


def _insert_entry(db, report_id: str, *, bucket="polyrisk-worm-audit",
                  key="reports/a.json", version="v1", mode="COMPLIANCE",
                  retain="now() + interval '2 years'", content_hash="a" * 64,
                  manifest_hash="b" * 64) -> None:
    db.sql(
        "INSERT INTO private.worm_entry"
        " (report_id, tenant_id, subject_id, bucket, object_key, object_version_id,"
        "  content_hash, manifest_hash, object_lock_mode, retain_until)"
        " SELECT r.id, r.tenant_id, r.subject_id,"
        f" '{bucket}', '{key}', '{version}', '{content_hash}', '{manifest_hash}',"
        f" '{mode}', {retain}"
        f"   FROM private.risk_report r WHERE r.id = '{report_id}';"
    )


def test_worm_entry_is_locked_in_compliance_mode_with_proof_chain(db):
    tenant_id, subject_id = _ready(db)
    report_id = _create_report(db)
    _insert_entry(db, report_id, key="reports/1.json", version="v1")
    _insert_entry(db, report_id, key="reports/2.json", version="v2",
                  content_hash="c" * 64)
    rows = db.sql(
        "SELECT seq, prev_hash, entry_hash, object_lock_mode,"
        "       retain_until > now()"
        f"  FROM private.worm_entry WHERE report_id='{report_id}' ORDER BY seq;"
    ).splitlines()
    assert len(rows) == 2
    first, second = (row.split("|") for row in rows)
    assert first[2] and second[2]          # prev_hash NULL puis chaîné
    assert first[0] == "1" and second[0] == "2"
    assert first[3] == second[3] == "COMPLIANCE"
    assert first[4] == second[4] == "t"
    # La chaîne est vérifiée en base, par un rôle de stockage soumis à RLS.
    verified = db.sql(
        "SET ROLE polyrisk_report_store;"
        f" SELECT seq, ok FROM private.verify_worm_chain('{report_id}') ORDER BY seq;"
    ).splitlines()
    assert [line.split("|") for line in verified] == [["1", "t"], ["2", "t"]]


def test_worm_entry_cannot_be_modified_or_deleted_before_retention(db):
    _ready(db)
    report_id = _create_report(db)
    _insert_entry(db, report_id)
    db.fails(
        f"UPDATE private.worm_entry SET content_hash='{'d' * 64}' WHERE report_id='{report_id}';",
        "immuable",
    )
    db.fails(
        f"DELETE FROM private.worm_entry WHERE report_id='{report_id}';",
        "échéance de rétention",
    )
    # Un rôle applicatif n'a de toute façon ni UPDATE ni DELETE.
    db.sql("GRANT polyrisk_report_store TO tester;")
    db.fails(
        f"SET ROLE polyrisk_report_store; UPDATE private.worm_entry "
        f"SET content_hash='{'d' * 64}' WHERE report_id='{report_id}';",
        "permission denied",
    )
    db.fails(
        f"SET ROLE polyrisk_report_store; DELETE FROM private.worm_entry "
        f"WHERE report_id='{report_id}';",
        "permission denied",
    )


def test_worm_rejects_non_compliance_mode_and_short_retention(db):
    _ready(db)
    report_id = _create_report(db)
    with pytest.raises(Exception) as excinfo:
        _insert_entry(db, report_id, mode="GOVERNANCE")
    assert "COMPLIANCE" in str(excinfo.value)
    with pytest.raises(Exception) as excinfo:
        _insert_entry(db, report_id, retain="now() + interval '1 day'")
    assert "rétention" in str(excinfo.value)


def test_worm_rls_isolates_identity_and_ignores_forged_gucs(db):
    _ready(db)
    report_id = _create_report(db)
    _insert_entry(db, report_id)

    tenant_b, subject_b = _seed_identity(db, tenant="tenant-b", subject="user-2")
    role = f"api_worm_{db.name}"
    db.sql(f"CREATE ROLE {role} LOGIN;")
    _register(db, role, tenant_b, subject_b)

    with psycopg.connect(_dsn(db.cluster, db.name, user=role)) as conn:
        with conn.transaction():
            conn.execute("SET LOCAL ROLE polyrisk_report_store")
            conn.execute("SELECT set_config('polyrisk.tenant_id', %s, true)",
                         (tenant_b,))
            conn.execute("SELECT set_config('polyrisk.subject_id', %s, true)",
                         (subject_b,))
            assert conn.execute(
                "SELECT count(*) FROM private.worm_entry"
            ).fetchone()[0] == 0
            assert conn.execute(
                "SELECT count(*) FROM private.verify_worm_chain(%s)", (report_id,)
            ).fetchone()[0] == 0
    # Le rôle de l'identité A voit bien son entrée.
    with psycopg.connect(_dsn(db.cluster, db.name)) as conn:
        with conn.transaction():
            conn.execute("SET LOCAL ROLE polyrisk_report_store")
            assert conn.execute(
                "SELECT count(*) FROM private.worm_entry"
            ).fetchone()[0] == 1


def test_worm_chain_detects_tampering_by_a_compromised_owner(db):
    _ready(db)
    report_id = _create_report(db)
    _insert_entry(db, report_id, key="reports/1.json", version="v1")
    _insert_entry(db, report_id, key="reports/2.json", version="v2",
                  content_hash="c" * 64)
    # Un propriétaire compromis désactive les triggers et altère une entrée.
    db.sql("ALTER TABLE private.worm_entry DISABLE TRIGGER worm_entry_immutable;")
    db.sql(f"UPDATE private.worm_entry SET content_hash = '{'e' * 64}' "
           f"WHERE report_id='{report_id}' AND seq = 2;")
    results = db.sql(
        f"SELECT seq, ok FROM private.verify_worm_chain('{report_id}') ORDER BY seq;"
    ).splitlines()
    assert [line.split("|") for line in results] == [["1", "t"], ["2", "f"]]
    # Supprimer une entrée intermédiaire casse aussi la chaîne.
    db.sql("ALTER TABLE private.worm_entry DISABLE TRIGGER worm_entry_chain_guard;")
    db.sql(f"DELETE FROM private.worm_entry WHERE report_id='{report_id}' AND seq = 1;")
    results = db.sql(
        f"SELECT seq, ok FROM private.verify_worm_chain('{report_id}') ORDER BY seq;"
    ).splitlines()
    assert results and results[0].split("|")[1] == "f"


def test_worm_entry_must_belong_to_report_identity(db):
    _ready(db)
    report_id = _create_report(db)
    other_tenant, other_subject = _seed_identity(db, tenant="tenant-b", subject="user-2")
    with pytest.raises(Exception) as excinfo:
        db.sql(
            "INSERT INTO private.worm_entry"
            " (report_id, tenant_id, subject_id, bucket, object_key, object_version_id,"
            "  content_hash, manifest_hash, object_lock_mode, retain_until)"
            f" VALUES ('{report_id}','{other_tenant}','{other_subject}',"
            "  'polyrisk-worm-audit','reports/x.json','v1',"
            f" '{'a' * 64}','{'b' * 64}','COMPLIANCE', now() + interval '30 days');"
        )
    assert "non liée au rapport" in str(excinfo.value)


# -- Adaptateur WORM : preuve déposée par la couche de déploiement --------------

def _worm(db):
    from adapters.worm_store import PostgresWormStore
    from api.auth import Principal

    tenant_id, subject_id = _ready(db)
    principal = Principal("user-1", "tenant-a", frozenset({"analyst"}), "jti-1")
    return PostgresWormStore(_dsn(db.cluster, db.name)), principal


def test_worm_adapter_records_and_verifies_proof(db):
    worm, principal = _worm(db)
    report_id = _create_report(db)
    manifest = [{"kind": "market_snapshot", "ref": "snap-a"}]
    proof = worm.record_worm_object(
        principal, report_id=report_id, bucket="polyrisk-worm-audit",
        object_key=f"reports/{report_id}/report.json", object_version_id="v1",
        content_hash="f" * 64, manifest=manifest,
        retain_until="2030-01-01T00:00:00+00:00",
    )
    assert proof.seq == 1 and proof.prev_hash is None
    assert len(proof.entry_hash) == 64 and len(proof.manifest_hash) == 64
    second = worm.record_worm_object(
        principal, report_id=report_id, bucket="polyrisk-worm-audit",
        object_key=f"reports/{report_id}/audit.json", object_version_id="v2",
        content_hash="e" * 64, manifest=manifest,
        retain_until="2030-01-01T00:00:00+00:00",
    )
    assert second.prev_hash == proof.entry_hash
    entries = worm.verify(principal, report_id)
    assert [entry["seq"] for entry in entries] == [1, 2]
    assert all(entry["ok"] for entry in entries)
    assert worm.chain_valid(principal, report_id) is True


def test_worm_adapter_other_identity_sees_nothing(db):
    worm, _principal = _worm(db)
    report_id = _create_report(db)
    other_tenant, other_subject = _seed_identity(db, tenant="tenant-b", subject="user-2")
    role = f"api_worm2_{db.name}"
    db.sql(f"CREATE ROLE {role} LOGIN;")
    _register(db, role, other_tenant, other_subject)
    from adapters.worm_store import PostgresWormStore
    from api.auth import Principal

    other = PostgresWormStore(_dsn(db.cluster, db.name, user=role))
    other_principal = Principal("user-2", "tenant-b", frozenset({"analyst"}), "jti-2")
    worm.record_worm_object(
        _principal, report_id=report_id, bucket="polyrisk-worm-audit",
        object_key="reports/a.json", object_version_id="v1",
        content_hash="f" * 64, manifest=[], retain_until="2030-01-01T00:00:00+00:00",
    )
    assert other.verify(other_principal, report_id) == []
    assert other.chain_valid(other_principal, report_id) is False


def test_worm_adapter_rejects_unknown_report_and_unregistered_identity(db):
    worm, _principal = _worm(db)
    from adapters.worm_store import PostgresWormStore
    from api.auth import Principal

    with pytest.raises(LookupError):
        worm.verify(_principal, "rr_not-a-uuid")
    probe = f"probe_worm_{db.name}"
    db.sql(f"CREATE ROLE {probe} LOGIN;")
    db.sql(f"GRANT polyrisk_identity_resolver, polyrisk_report_store TO {probe};")
    unregistered = PostgresWormStore(_dsn(db.cluster, db.name, user=probe))
    stranger = Principal("user-1", "tenant-a", frozenset({"analyst"}), "jti-3")
    with pytest.raises(LookupError):
        unregistered.record_worm_object(
            stranger, report_id="00000000-0000-0000-0000-000000000000",
            bucket="polyrisk-worm-audit", object_key="reports/x.json",
            object_version_id="v1", content_hash="f" * 64, manifest=[],
            retain_until="2030-01-01T00:00:00+00:00",
        )
    unregistered.close()
