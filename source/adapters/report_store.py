"""Persistance PostgreSQL des rapports API v1 — implémentation d'ADR-0001.

Le magasin applique le contrat de persistance retenu :
  * la chaîne JWT ``(issuer, tenant, subject)`` n'est jamais convertie en UUID ;
    elle est résolue par ``private.resolve_api_identity`` (registre 0064) ;
  * ``env_id`` est résolu par empreinte exacte dans ``market.compute_env`` ;
    un environnement inconnu ou différent fait échouer la création ;
  * rapport, provenance et références ``report_input`` sont écrits dans une
    seule transaction ;
  * ``private.risk_report.id`` (UUID DB) devient le ``report_id`` API ; le
    ``score_id`` dérivé est conservé dans une colonne dédiée ;
  * toutes les lectures passent par la RLS de ``polyrisk_report_store`` limitée
    au sujet ET au locataire de la session.

Ce module vit hors de ``api/`` : le paquet API reste sans pilote SQL (garde AST).
"""
from __future__ import annotations

import hashlib
import json
import math
import os
import platform
from dataclasses import dataclass
from datetime import datetime
from typing import Any

import numpy as np
import scipy
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb
from psycopg_pool import ConnectionPool

from api.auth import ISSUER, Principal
from api.schemas import AuditResponse, ReportResponse

DNS_ENV = "POLYRISK_REPORT_STORE_DSN"


def environment_fingerprint() -> tuple[str, dict[str, Any]]:
    """Empreinte exacte de l'environnement de calcul (cf. ADR-0001 §2-3).

    Retourne ``(env_hash, row)`` où ``row`` contient les colonnes attendues de
    ``market.compute_env``. L'adaptateur refuse d'écrire si aucune ligne ne
    correspond à cette empreinte.
    """
    try:
        blas = json.loads(os.environ.get("POLYRISK_BLAS_LAPACK_INFO", "{}"))
    except json.JSONDecodeError:
        blas = {}
    fields = {
        "code_commit": os.environ.get("POLYRISK_CODE_COMMIT", ""),
        "container_digest": os.environ.get("POLYRISK_CONTAINER_DIGEST", ""),
        "dependency_lock_hash": os.environ.get("POLYRISK_DEPENDENCY_LOCK_HASH", ""),
        "python_version": platform.python_version(),
        "numpy_version": np.__version__,
        "scipy_version": scipy.__version__,
        "highs_version": os.environ.get("POLYRISK_HIGHS_VERSION") or None,
        "blas_lapack_info": blas,
        "rng_algorithm": os.environ.get("POLYRISK_RNG_ALGORITHM", "pcg64"),
    }
    canonical = json.dumps(fields, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest(), fields


@dataclass(frozen=True)
class StoredReport:
    """Même forme que ``_StoredReport`` du magasin en mémoire."""

    tenant: str
    subject: str
    report: ReportResponse
    audit: AuditResponse


def _json_safe(value: Any) -> Any:
    """Remplace les flottants non finis pour un JSONB PostgreSQL valide."""
    if isinstance(value, float):
        return value if math.isfinite(value) else None
    if isinstance(value, dict):
        return {k: _json_safe(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_json_safe(v) for v in value]
    return value


def _db_quality(status: str) -> str:
    """Mapping exhaustif explicitement testé vers le CHECK de risk_report.

    Les statuts API plus fins (``stale``, ``repaired``) sont conservés dans le
    JSON ``results`` et ne sont jamais rabattus sur ``validated``. Ils sont
    enregistrés en base comme ``unvalidated``, ce qui reste fidèle au fait que
    le rapport n'est pas validé au sens strict.
    """
    if status in ("validated", "unvalidated", "unavailable"):
        return status
    return "unvalidated"


class PostgresReportStore:
    """Adaptateur ``ReportStore`` appuyé sur les tables existantes (migration 0065).

    Le compte de connexion doit être membre de ``polyrisk_identity_resolver`` et
    de ``polyrisk_report_store`` (rôles NOLOGIN) ; l'adaptateur endosse chacun
    pour sa partie dans la même transaction.
    """

    def __init__(
        self,
        dsn: str,
        *,
        identity_role: str = "polyrisk_identity_resolver",
        store_role: str = "polyrisk_report_store",
        issuer: str = ISSUER,
        pool_min: int = 1,
        pool_max: int = 10,
    ) -> None:
        for role in (identity_role, store_role):
            if not _is_identifier(role):
                raise ValueError("nom de rôle SQL invalide")
        self._dsn = dsn
        self._identity_role = identity_role
        self._store_role = store_role
        self._issuer = issuer
        self._pool = ConnectionPool(
            conninfo=dsn, min_size=pool_min, max_size=pool_max,
            open=True, kwargs={"row_factory": dict_row},
        )

    def close(self) -> None:
        self._pool.close()

    # -- contexte ------------------------------------------------------------
    def _resolve(self, conn, principal: Principal) -> tuple[str, str]:
        conn.execute(f"SET LOCAL ROLE {self._identity_role}")
        row = conn.execute(
            "SELECT tenant_id, subject_id FROM private.resolve_api_identity(%s,%s,%s)",
            (self._issuer, principal.tenant, principal.subject),
        ).fetchone()
        if row is None:
            raise _identity_error()
        return str(row["tenant_id"]), str(row["subject_id"])

    def _enter_store_role(self, conn, tenant_id: str, subject_id: str) -> None:
        conn.execute(f"SET LOCAL ROLE {self._store_role}")
        conn.execute(
            "SELECT set_config('polyrisk.subject_id', %s, true),"
            "       set_config('polyrisk.tenant_id', %s, true)",
            (subject_id, tenant_id),
        )

    # -- écriture ------------------------------------------------------------
    def put(self, principal: Principal, report: ReportResponse, audit: AuditResponse) -> StoredReport:
        env_hash, env = environment_fingerprint()
        payload = _json_safe(report.model_dump(mode="json"))
        with self._pool.connection() as conn:
            with conn.transaction():
                tenant_id, subject_id = self._resolve(conn, principal)
                self._enter_store_role(conn, tenant_id, subject_id)
                env_row = conn.execute(
                    "SELECT id, env_hash, code_commit, python_version,"
                    "       numpy_version, scipy_version"
                    "  FROM market.compute_env WHERE env_hash = %s",
                    (env_hash,),
                ).fetchone()
                if env_row is None or any(
                    env_row[field] != env[field] for field in (
                        "code_commit", "python_version", "numpy_version", "scipy_version"
                    )
                ):
                    raise _unregistered_environment()
                env_id = env_row["id"]
                results = {
                    **payload,
                    "environment_id": env_hash,
                    "score_id": report.score_id,
                }
                manifest = (
                    _json_safe(audit.data_snapshot_manifest)
                    if audit.data_snapshot_manifest else []
                )
                as_of = datetime.fromisoformat(report.as_of)
                row = conn.execute(
                    "INSERT INTO private.risk_report"
                    " (subject_id, tenant_id, as_of, horizon, formula_version,"
                    "  input_hash, quality_status, results, score_id)"
                    " VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s)"
                    " ON CONFLICT DO NOTHING"
                    " RETURNING id",
                    (
                        subject_id, tenant_id, as_of, report.horizon,
                        report.formula_version, report.input_hash,
                        _db_quality(report.status), Jsonb(results), report.score_id,
                    ),
                ).fetchone()
                if row is not None:
                    report_id = str(row["id"])
                    conn.execute(
                        "INSERT INTO private.risk_report_provenance"
                        " (report_id, env_id, normalized_input_hash, horizon,"
                        "  tolerance_regime, review_status, data_snapshot_manifest)"
                        " VALUES (%s,%s,%s,%s,%s,%s,%s)",
                        (
                            report_id, env_id, audit.normalized_input_hash,
                            report.horizon, audit.tolerance_regime,
                            audit.review_status, Jsonb(manifest),
                        ),
                    )
                    for kind, ref_id in _report_inputs(report):
                        conn.execute(
                            "INSERT INTO private.report_input (report_id, kind, ref_id)"
                            " VALUES (%s,%s,%s) ON CONFLICT DO NOTHING",
                            (report_id, kind, ref_id),
                        )
                else:
                    existing = conn.execute(
                        "SELECT id FROM private.risk_report"
                        " WHERE tenant_id=%s AND subject_id=%s AND as_of=%s"
                        "   AND formula_version=%s AND input_hash=%s",
                        (tenant_id, subject_id, as_of, report.formula_version,
                         report.input_hash),
                    ).fetchone()
                    if existing is None:
                        raise _not_found("report_not_found", "rapport introuvable")
                    report_id = str(existing["id"])
                stored = self._load(conn, report_id, principal)
        return stored

    # -- lectures ------------------------------------------------------------
    def _read(self, principal: Principal, sql: str, params: tuple) -> StoredReport:
        with self._pool.connection() as conn:
            with conn.transaction():
                tenant_id, subject_id = self._resolve(conn, principal)
                self._enter_store_role(conn, tenant_id, subject_id)
                row = conn.execute(sql, params).fetchone()
                if row is None:
                    raise _not_found("report_not_found", "rapport introuvable")
                return self._load(conn, str(row["id"]), principal)

    def get(self, report_id: str, principal: Principal) -> StoredReport:
        return self._read(
            principal,
            "SELECT id FROM private.risk_report WHERE id = %s",
            (report_id,),
        )

    def by_score_id(self, score_id: str, principal: Principal) -> StoredReport:
        return self._read(
            principal,
            "SELECT id FROM private.risk_report WHERE score_id = %s",
            (score_id,),
        )

    def _load(self, conn, report_id: str, principal: Principal) -> StoredReport:
        row = conn.execute(
            "SELECT r.id, r.as_of, r.horizon, r.formula_version, r.input_hash,"
            "       r.quality_status, r.results, r.score_id,"
            "       p.normalized_input_hash, p.tolerance_regime, p.review_status,"
            "       p.data_snapshot_manifest, e.env_hash, e.code_commit,"
            "       e.python_version, e.numpy_version, e.scipy_version"
            "  FROM private.risk_report r"
            "  JOIN private.risk_report_provenance p ON p.report_id = r.id"
            "  JOIN market.compute_env e ON e.id = p.env_id"
            " WHERE r.id = %s",
            (report_id,),
        ).fetchone()
        if row is None:
            raise _not_found("report_not_found", "rapport introuvable")
        stored = row["results"] or {}
        as_of = stored.get("as_of") or row["as_of"].isoformat()
        status = stored.get("status") or row["quality_status"]
        report = ReportResponse(
            report_id=str(row["id"]),
            score_id=row["score_id"] or stored.get("score_id", ""),
            as_of=as_of,
            horizon=stored.get("horizon", row["horizon"]),
            formula_version=stored.get("formula_version", row["formula_version"]),
            status=status,
            input_hash=stored.get("input_hash", row["input_hash"]),
            input_snapshot_ids=stored.get("input_snapshot_ids", []),
            environment_id=stored.get("environment_id", row["env_hash"]),
            data_quality=stored.get("data_quality", "unavailable"),
            staleness=stored.get("staleness", {
                "status": "unknown", "max_age_s": None, "ttl_s": 0, "as_of": as_of
            }),
            warnings=stored.get("warnings", []),
            metrics=stored.get("metrics", {}),
        )
        audit = AuditResponse(
            score_id=report.score_id,
            report_id=report.report_id,
            formula_version=report.formula_version,
            input_hash=report.input_hash,
            normalized_input_hash=row["normalized_input_hash"],
            as_of=as_of,
            horizon=report.horizon,
            environment_id=row["env_hash"],
            code_commit=row["code_commit"] or "",
            code_commit_registered=bool(row["code_commit"]),
            python_version=row["python_version"],
            numpy_version=row["numpy_version"],
            scipy_version=row["scipy_version"],
            data_snapshot_manifest=row["data_snapshot_manifest"] or [],
            input_snapshot_ids=report.input_snapshot_ids,
            warnings=report.warnings,
            tolerance_regime=row["tolerance_regime"],
            review_status=row["review_status"],
        )
        return StoredReport(principal.tenant, principal.subject, report, audit)


def _report_inputs(report: ReportResponse) -> list[tuple[str, str]]:
    """Références typées à partir des snapshots cités par le rapport.

    Le contrat API ne fournit que ``source_snapshot_id`` par marché ; on ne
    fabrique pas de type plus précis que ``market_snapshot`` et on n'invente
    aucune ligne quand l'identifiant est absent.
    """
    return [("market_snapshot", sid) for sid in report.input_snapshot_ids if sid]


def _not_found(code: str, message: str):
    from fastapi import HTTPException, status

    return HTTPException(
        status_code=status.HTTP_404_NOT_FOUND,
        detail={"code": code, "message": message},
    )


def _identity_error():
    from fastapi import HTTPException, status

    return HTTPException(
        status_code=status.HTTP_403_FORBIDDEN,
        detail={"code": "identity_not_registered",
                "message": "identité non résolue dans le registre"},
    )


def _unregistered_environment():
    from fastapi import HTTPException, status

    return HTTPException(
        status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
        detail={"code": "environment_unregistered",
                "message": "environnement de calcul non enregistré (compute_env)"},
    )


def _is_identifier(value: str) -> bool:
    import re

    return bool(re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", value))


def store_from_env() -> PostgresReportStore | None:
    """Construit le magasin depuis ``POLYRISK_REPORT_STORE_DSN``, ou ``None``."""
    dsn = os.environ.get(DNS_ENV)
    if not dsn:
        return None
    return PostgresReportStore(
        dsn,
        identity_role=os.environ.get("POLYRISK_IDENTITY_ROLE", "polyrisk_identity_resolver"),
        store_role=os.environ.get("POLYRISK_REPORT_STORE_ROLE", "polyrisk_report_store"),
    )
