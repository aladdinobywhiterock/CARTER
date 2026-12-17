#!/usr/bin/env python3
"""Publication d'un rapport dans le stockage WORM (S3 Object Lock COMPLIANCE).

Ce script est la « couche de déploiement » que l'application ne peut pas porter :
`boto3` est interdit dans les paquets applicatifs. Il dépose l'objet verrouillé
côté S3, puis enregistre la preuve dans `private.worm_entry` via
`adapters.worm_store.PostgresWormStore` (migration 0067). Il n'écrit aucun
secret et n'imprime pas de matériel de clé.

Usage :
    python scripts/worm_publish.py --bucket polyrisk-worm-audit \
        --report-id <uuid> --content-file report.json \
        --object-key reports/<uuid>/report.json \
        --retain-until 2030-01-01T00:00:00+00:00 \
        --report-store-dsn 'host=... dbname=... user=...' \
        --subject user-1 --tenant tenant-a

La preuve n'est enregistrée que si S3 a rendu un `VersionId` : sans version
verrouillée, aucune ligne `worm_entry` n'est créée.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
from datetime import datetime
from typing import Any, Mapping


def content_hash(payload: bytes) -> str:
    return hashlib.sha256(payload).hexdigest()


def parse_retain_until(value: str) -> datetime:
    parsed = datetime.fromisoformat(value)
    if parsed.tzinfo is None:
        raise SystemExit("--retain-until doit porter un fuseau (ISO 8601)")
    return parsed


def publish(
    *,
    s3: Any,
    bucket: str,
    object_key: str,
    payload: bytes,
    retain_until: datetime,
    manifest: Any,
) -> Mapping[str, str]:
    """Dépose l'objet en COMPLIANCE et retourne la version rendue par S3."""
    result = s3.put_object(
        Bucket=bucket,
        Key=object_key,
        Body=payload,
        ContentType="application/json",
        ObjectLockMode="COMPLIANCE",
        ObjectLockRetainUntilDate=retain_until,
    )
    version_id = result.get("VersionId")
    if not isinstance(version_id, str) or not version_id:
        raise RuntimeError(
            "S3 n'a pas rendu de VersionId : le bucket n'a pas le versioning "
            "activé, aucune preuve WORM n'est enregistrée"
        )
    return {
        "bucket": bucket,
        "object_key": object_key,
        "object_version_id": version_id,
        "content_hash": content_hash(payload),
        "manifest_hash": manifest_hash(manifest),
    }


def manifest_hash(manifest: Any) -> str:
    canonical = json.dumps(manifest, sort_keys=True, separators=(",", ":"),
                           ensure_ascii=False, default=str)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def publish_and_record(
    *,
    s3: Any,
    bucket: str,
    object_key: str,
    payload: bytes,
    retain_until: datetime,
    manifest: Any,
    report_id: str,
    principal: Any,
    worm_store: Any,
) -> Any:
    """Dépose puis enregistre la preuve ; l'ordre S3 -> base est imposé."""
    proof = publish(
        s3=s3, bucket=bucket, object_key=object_key, payload=payload,
        retain_until=retain_until, manifest=manifest,
    )
    return worm_store.record_worm_object(
        principal,
        report_id=report_id,
        bucket=proof["bucket"],
        object_key=proof["object_key"],
        object_version_id=proof["object_version_id"],
        content_hash=proof["content_hash"],
        manifest=manifest,
        retain_until=retain_until.isoformat(),
    )


def _build_principal(subject: str, tenant: str, roles: list[str]):
    from api.auth import Principal

    return Principal(subject=subject, tenant=tenant, roles=frozenset(roles), token_id="worm-publish")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bucket", required=True)
    parser.add_argument("--object-key", required=True)
    parser.add_argument("--content-file", required=True)
    parser.add_argument("--report-id", required=True)
    parser.add_argument("--retain-until", required=True)
    parser.add_argument("--manifest-file", default="")
    parser.add_argument("--region", default="")
    parser.add_argument("--report-store-dsn", default="")
    parser.add_argument("--subject", required=True)
    parser.add_argument("--tenant", required=True)
    parser.add_argument("--role", action="append", default=["analyst"])
    args = parser.parse_args(argv)

    try:
        import boto3  # noqa: PLC0415 - outil de déploiement hors paquet applicatif
    except ImportError:
        print("ERREUR: boto3 est requis sur la machine de déploiement", file=sys.stderr)
        return 2
    if not boto3.Session().get_credentials():
        print("ERREUR: aucun identifiant AWS actif (aucun objet déposé)", file=sys.stderr)
        return 2
    if not args.report_store_dsn:
        print("ERREUR: --report-store-dsn est requis pour enregistrer la preuve",
              file=sys.stderr)
        return 2

    with open(args.content_file, "rb") as handle:
        payload = handle.read()
    manifest = []
    if args.manifest_file:
        with open(args.manifest_file, encoding="utf-8") as handle:
            manifest = json.load(handle)

    session = boto3.session.Session(region_name=args.region or None)
    from adapters.worm_store import PostgresWormStore

    store = PostgresWormStore(args.report_store_dsn)
    try:
        proof = publish_and_record(
            s3=session.client("s3"),
            bucket=args.bucket,
            object_key=args.object_key,
            payload=payload,
            retain_until=parse_retain_until(args.retain_until),
            manifest=manifest,
            report_id=args.report_id,
            principal=_build_principal(args.subject, args.tenant, args.role),
            worm_store=store,
        )
    finally:
        store.close()
    print(json.dumps({
        "report_id": proof.report_id, "seq": proof.seq,
        "object_version_id": proof.object_version_id,
        "entry_hash": proof.entry_hash, "prev_hash": proof.prev_hash,
    }, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
