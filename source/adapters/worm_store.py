"""DB-05 — enregistrement et vérification des preuves WORM (S3 Object Lock).

Ce module ne déplace aucun objet et n'importe aucun SDK cloud : la couche de
déploiement dépose l'objet dans un bucket S3 verrouillé en mode COMPLIANCE
(rétention et versioning) puis appelle ``record_worm_object`` avec l'identifiant
de version rendu par S3. La base refuse ensuite toute modification/suppression
avant l'échéance et calcule la chaîne de preuve (``private.worm_entry``,
migration 0067).

Le rôle de connexion reste soumis à la RLS : il ne voit et n'enregistre que les
objets des rapports de son identité ``session_user``.
"""
from __future__ import annotations

import json
import os
import uuid
from dataclasses import dataclass
from typing import Any

from psycopg.rows import dict_row
from psycopg_pool import ConnectionPool

from api.auth import ISSUER, Principal

DSN_ENV = "POLYRISK_WORM_DSN"
_DEFAULT_DSN_ENV = "POLYRISK_REPORT_STORE_DSN"


def canonical_manifest_hash(manifest: Any) -> str:
    """SHA-256 du manifeste en JSON canonique (séparateurs stables, clés triées)."""
    import hashlib

    canonical = json.dumps(manifest, sort_keys=True, separators=(",", ":"),
                           ensure_ascii=False, default=str)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


@dataclass(frozen=True)
class WormProof:
    seq: int
    report_id: str
    bucket: str
    object_key: str
    object_version_id: str
    content_hash: str
    manifest_hash: str
    retain_until: str
    entry_hash: str
    prev_hash: str | None


def _is_identifier(value: str) -> bool:
    import re

    return bool(re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", value))


class PostgresWormStore:
    def __init__(
        self,
        dsn: str,
        *,
        identity_role: str = "polyrisk_identity_resolver",
        store_role: str = "polyrisk_report_store",
        issuer: str = ISSUER,
        pool_min: int = 1,
        pool_max: int = 4,
    ) -> None:
        for role in (identity_role, store_role):
            if not _is_identifier(role):
                raise ValueError("nom de rôle SQL invalide")
        self._issuer = issuer
        self._identity_role = identity_role
        self._store_role = store_role
        self._pool = ConnectionPool(
            conninfo=dsn, min_size=pool_min, max_size=pool_max,
            open=True, kwargs={"row_factory": dict_row},
        )

    def close(self) -> None:
        self._pool.close()

    def _resolve(self, conn, principal: Principal) -> tuple[str, str]:
        conn.execute(f"SET LOCAL ROLE {self._identity_role}")
        row = conn.execute(
            "SELECT tenant_id, subject_id"
            "  FROM private.resolve_api_identity_for_session(%s,%s,%s)",
            (self._issuer, principal.tenant, principal.subject),
        ).fetchone()
        if row is None:
            raise LookupError("identity_not_registered")
        return str(row["tenant_id"]), str(row["subject_id"])

    def record_worm_object(
        self,
        principal: Principal,
        *,
        report_id: str,
        bucket: str,
        object_key: str,
        object_version_id: str,
        content_hash: str,
        manifest: Any,
        retain_until: str,
    ) -> WormProof:
        """Enregistre la preuve d'un objet déjà déposé et verrouillé côté S3."""
        manifest_hash = canonical_manifest_hash(manifest)
        try:
            canonical_report = str(uuid.UUID(report_id))
        except (ValueError, AttributeError, TypeError):
            raise LookupError("report_not_found") from None
        with self._pool.connection() as conn:
            with conn.transaction():
                tenant_id, subject_id = self._resolve(conn, principal)
                conn.execute(f"SET LOCAL ROLE {self._store_role}")
                row = conn.execute(
                    "INSERT INTO private.worm_entry"
                    " (report_id, tenant_id, subject_id, bucket, object_key,"
                    "  object_version_id, content_hash, manifest_hash,"
                    "  object_lock_mode, retain_until)"
                    " VALUES (%s,%s,%s,%s,%s,%s,%s,%s,'COMPLIANCE',%s)"
                    " RETURNING seq, prev_hash, entry_hash, retain_until,"
                    "           bucket, object_key, object_version_id,"
                    "           content_hash, manifest_hash",
                    (canonical_report, tenant_id, subject_id, bucket, object_key,
                     object_version_id, content_hash, manifest_hash, retain_until),
                ).fetchone()
            return WormProof(
                seq=int(row["seq"]),
                report_id=canonical_report,
                bucket=row["bucket"],
                object_key=row["object_key"],
                object_version_id=row["object_version_id"],
                content_hash=row["content_hash"],
                manifest_hash=row["manifest_hash"],
                retain_until=row["retain_until"].isoformat(),
                entry_hash=row["entry_hash"],
                prev_hash=row["prev_hash"],
            )

    def verify(self, principal: Principal, report_id: str) -> list[dict[str, Any]]:
        """Vérifie la chaîne de preuve d'un rapport (RLS de l'identité)."""
        try:
            canonical_report = str(uuid.UUID(report_id))
        except (ValueError, AttributeError, TypeError):
            raise LookupError("report_not_found") from None
        with self._pool.connection() as conn:
            with conn.transaction():
                self._resolve(conn, principal)
                conn.execute(f"SET LOCAL ROLE {self._store_role}")
                rows = conn.execute(
                    "SELECT seq, entry_hash, prev_hash, recomputed_hash, ok"
                    "  FROM private.verify_worm_chain(%s) ORDER BY seq",
                    (canonical_report,),
                ).fetchall()
        return [
            {
                "seq": int(row["seq"]),
                "entry_hash": row["entry_hash"],
                "prev_hash": row["prev_hash"],
                "recomputed_hash": row["recomputed_hash"],
                "ok": bool(row["ok"]),
            }
            for row in rows
        ]

    def chain_valid(self, principal: Principal, report_id: str) -> bool:
        entries = self.verify(principal, report_id)
        return bool(entries) and all(entry["ok"] for entry in entries)


def store_from_env() -> PostgresWormStore | None:
    dsn = os.environ.get(DSN_ENV) or os.environ.get(_DEFAULT_DSN_ENV)
    if not dsn:
        return None
    return PostgresWormStore(dsn)
