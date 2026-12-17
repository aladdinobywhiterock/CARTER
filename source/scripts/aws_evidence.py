#!/usr/bin/env python3
"""Collecte de preuves AWS pour POLYRISK (DB-05, DB-06, G0/G1/G2).

Ce script ne modifie aucune ressource durable. Il interroge AWS (KMS, S3,
CloudTrail, STS, et optionnellement PostgreSQL/RDS) et écrit un rapport JSON
horodaté, sans jamais inclure de matériel de clé. Il sort en code 1 si au moins
un contrôle obligatoire échoue, 2 si la configuration manque.

Prérequis : identifiants AWS actifs (profil, variables ou rôle de déploiement)
et `boto3` installé uniquement sur la machine d'audit — l'application n'en
dépend pas (`ci/dependency_allowlist.toml` l'interdit dans le paquet).

Usage :
    python scripts/aws_evidence.py \
        --region eu-west-1 \
        --kms-key v1=arn:aws:kms:eu-west-1:123456789012:key/xxxx \
        --bucket polyrisk-worm-audit \
        --rds-dsn 'host=... dbname=... user=...' \
        --output aws_evidence.json

`--probe-delete` dépose un objet de test verrouillé en mode COMPLIANCE puis
tente de supprimer sa version : le refus attendu est une preuve que la
rétention résiste, y compris à un principal privilégié. Sans cette option, seul
la configuration du bucket est contrôlée.
"""
from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime, timedelta, timezone
from typing import Any, Callable, Mapping

ALLOWED_KMS_SPECS = frozenset({"RSA_2048", "RSA_3072", "RSA_4096"})


def _check(report: dict[str, Any], check_id: str, ok: bool, detail: str) -> None:
    report["checks"].append({"id": check_id, "ok": bool(ok), "detail": detail})


def _error_text(exc: Exception) -> str:
    # Le message d'une erreur AWS ne contient pas de secret ; on le borne quand
    # même pour éviter de recopier une réponse HTTP entière.
    return f"{type(exc).__name__}: {str(exc)[:200]}"


def collect_kms_evidence(
    report: dict[str, Any], kms: Any, keys: Mapping[str, str]
) -> None:
    for kid, key_id in keys.items():
        prefix = f"kms.{kid}"
        try:
            metadata = kms.describe_key(KeyId=key_id)["KeyMetadata"]
        except Exception as exc:  # noqa: BLE001 - preuve d'échec
            _check(report, f"{prefix}.describe", False, _error_text(exc))
            continue
        _check(report, f"{prefix}.enabled", metadata.get("Enabled") is True,
               f"KeyState={metadata.get('KeyState')}")
        _check(report, f"{prefix}.sign_verify",
               metadata.get("KeyUsage") == "SIGN_VERIFY"
               and metadata.get("KeySpec") in ALLOWED_KMS_SPECS,
               f"KeyUsage={metadata.get('KeyUsage')} KeySpec={metadata.get('KeySpec')}")
        _check(report, f"{prefix}.origin",
               metadata.get("Origin", "AWS_KMS") == "AWS_KMS",
               f"Origin={metadata.get('Origin')}")
        try:
            public_key = kms.get_public_key(KeyId=key_id).get("PublicKey")
            _check(report, f"{prefix}.public_key", bool(public_key),
                   "clé publique KMS récupérée" if public_key else "absente")
        except Exception as exc:  # noqa: BLE001
            _check(report, f"{prefix}.public_key", False, _error_text(exc))
        try:
            rotation = kms.get_key_rotation_status(KeyId=key_id)
            # AWS ne fait pas tourner automatiquement les clés asymétriques :
            # la rotation est l'ajout d'un kid dans l'anneau, pas ce drapeau.
            report["rotation"].append({
                "kid": kid, "rotation_enabled": bool(rotation.get("RotationEnabled")),
                "note": "clé asymétrique : rotation explicite par anneau de kid",
            })
        except Exception as exc:  # noqa: BLE001
            report["rotation"].append({"kid": kid, "error": _error_text(exc)})


def collect_s3_evidence(
    report: dict[str, Any], s3: Any, bucket: str, *, probe_delete: bool
) -> None:
    try:
        versioning = s3.get_bucket_versioning(Bucket=bucket).get("Status")
        _check(report, "s3.versioning", versioning == "Enabled", f"Status={versioning}")
    except Exception as exc:  # noqa: BLE001
        _check(report, "s3.versioning", False, _error_text(exc))
    try:
        config = s3.get_bucket_object_lock_configuration(Bucket=bucket)
        enabled = config.get("ObjectLockConfiguration", {}).get("ObjectLockEnabled")
        _check(report, "s3.object_lock_enabled", enabled == "Enabled",
               f"ObjectLockEnabled={enabled}")
        rule = config.get("ObjectLockConfiguration", {}).get("Rule", {})
        retention = rule.get("DefaultRetention", {})
        mode = retention.get("Mode")
        duration = retention.get("Days") or retention.get("Years")
        _check(report, "s3.default_retention",
               mode == "COMPLIANCE" and bool(duration),
               f"Mode={mode} Days={retention.get('Days')} Years={retention.get('Years')}")
    except Exception as exc:  # noqa: BLE001
        _check(report, "s3.object_lock_enabled", False, _error_text(exc))
    if not probe_delete:
        report["notes"].append(
            "probe-delete non demandé : la résistance réelle à la suppression n'est pas prouvée"
        )
        return
    key = f"evidence/probe-{datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')}.json"
    retain_until = datetime.now(timezone.utc) + timedelta(days=1)
    body = json.dumps({"purpose": "polyrisk-worm-readiness-probe"}).encode()
    try:
        put = s3.put_object(
            Bucket=bucket, Key=key, Body=body, ContentType="application/json",
            ObjectLockMode="COMPLIANCE", ObjectLockRetainUntilDate=retain_until,
        )
    except Exception as exc:  # noqa: BLE001
        _check(report, "s3.locked_put", False, _error_text(exc))
        return
    version_id = put.get("VersionId")
    _check(report, "s3.locked_put", bool(version_id), f"Key={key} VersionId={version_id}")
    try:
        head = s3.head_object(Bucket=bucket, Key=key, VersionId=version_id)
        retention = head.get("ObjectLockMode") or s3.get_object_retention(
            Bucket=bucket, Key=key, VersionId=version_id
        ).get("Retention", {}).get("Mode")
        _check(report, "s3.object_retention_mode", retention == "COMPLIANCE",
               f"Mode={retention}")
    except Exception as exc:  # noqa: BLE001
        _check(report, "s3.object_retention_mode", False, _error_text(exc))
    try:
        s3.delete_object(Bucket=bucket, Key=key, VersionId=version_id)
    except Exception as exc:  # noqa: BLE001
        _check(report, "s3.delete_refused", True,
               f"suppression refusée ({type(exc).__name__})")
    else:
        _check(report, "s3.delete_refused", False,
               "un objet COMPLIANCE a été supprimé : la rétention ne tient pas")


def collect_cloudtrail_evidence(
    report: dict[str, Any], cloudtrail: Any, region: str
) -> None:
    try:
        trails = cloudtrail.describe_trails(includeShadowTrails=True).get("trailList", [])
    except Exception as exc:  # noqa: BLE001
        _check(report, "cloudtrail.trails", False, _error_text(exc))
        return
    relevant = [trail for trail in trails
                if trail.get("HomeRegion") == region or trail.get("IsMultiRegionTrail")]
    _check(report, "cloudtrail.trails", bool(relevant),
           ", ".join(str(trail.get("Name")) for trail in relevant) or "aucun sentier")
    for trail in relevant:
        name = trail["Name"]
        try:
            status = cloudtrail.get_trail_status(Name=name)
            _check(report, f"cloudtrail.{name}.logging",
                   bool(status.get("IsLogging")),
                   f"LatestDeliveryTime={status.get('LatestDeliveryTime')}")
        except Exception as exc:  # noqa: BLE001
            _check(report, f"cloudtrail.{name}.logging", False, _error_text(exc))


def collect_identity_evidence(report: dict[str, Any], sts: Any) -> None:
    try:
        ident = sts.get_caller_identity()
        report["identity"] = {
            "account": ident.get("Account"),
            "arn": ident.get("Arn"),
        }
        _check(report, "sts.caller_identity", bool(ident.get("Account")),
               f"Account={ident.get('Account')}")
    except Exception as exc:  # noqa: BLE001
        _check(report, "sts.caller_identity", False, _error_text(exc))


def build_report(
    *,
    region: str,
    keys: Mapping[str, str],
    bucket: str,
    probe_delete: bool,
    kms: Any = None,
    s3: Any = None,
    cloudtrail: Any = None,
    sts: Any = None,
    db_probe: Callable[[], Mapping[str, Any]] | None = None,
) -> dict[str, Any]:
    """Construit le rapport. Les clients sont injectés (testables), aucun réseau ici."""
    report: dict[str, Any] = {
        "tool": "scripts/aws_evidence.py",
        "collected_at": datetime.now(timezone.utc).isoformat(),
        "region": region,
        "checks": [],
        "rotation": [],
        "identity": {},
        "db_identity": {},
        "notes": [],
    }
    if sts is not None:
        collect_identity_evidence(report, sts)
    if kms is not None:
        collect_kms_evidence(report, kms, keys)
    if s3 is not None:
        collect_s3_evidence(report, s3, bucket, probe_delete=probe_delete)
    if cloudtrail is not None:
        collect_cloudtrail_evidence(report, cloudtrail, region)
    if db_probe is not None:
        try:
            report["db_identity"] = dict(db_probe())
            info = report["db_identity"]
            _check(report, "rds.iam_role_member", bool(info.get("rds_iam_member")),
                   f"user={info.get('session_user')} rds_iam_member={info.get('rds_iam_member')}")
            _check(report, "rds.principal_registered",
                   bool(info.get("principal_registered")),
                   f"principal_registered={info.get('principal_registered')}")
        except Exception as exc:  # noqa: BLE001
            _check(report, "rds.iam_role_member", False, _error_text(exc))
    failed = [check for check in report["checks"] if not check["ok"]]
    report["summary"] = {
        "total": len(report["checks"]),
        "ok": len(report["checks"]) - len(failed),
        "failed": len(failed),
        "verdict": "PASS" if report["checks"] and not failed else "FAIL",
    }
    return report


def _db_probe(dsn: str) -> Callable[[], Mapping[str, Any]]:
    def probe() -> Mapping[str, Any]:
        import psycopg  # import différé : la collecte DB est optionnelle

        with psycopg.connect(dsn) as conn:
            session_user = conn.execute("SELECT session_user::text").fetchone()[0]
            rds_iam = conn.execute(
                "SELECT count(*) > 0 FROM pg_roles WHERE rolname = 'rds_iam'"
            ).fetchone()[0]
            member = conn.execute(
                "SELECT coalesce((SELECT pg_has_role(current_user, r.oid, 'MEMBER') "
                "  FROM pg_roles r WHERE r.rolname = 'rds_iam'), false)"
            ).fetchone()[0]
            registered = conn.execute(
                "SELECT EXISTS (SELECT 1 FROM private.api_db_principal p "
                " WHERE p.role_name = session_user AND p.revoked_at IS NULL)"
            ).fetchone()[0]
            return {
                "session_user": session_user,
                "rds_iam_role_present": bool(rds_iam),
                "rds_iam_member": bool(member),
                "principal_registered": bool(registered),
            }
    return probe


def _parse_keys(values: list[str] | None) -> dict[str, str]:
    keys: dict[str, str] = {}
    for value in values or []:
        if "=" not in value:
            raise SystemExit(f"--kms-key attend KID=ARN, reçu {value!r}")
        kid, key_id = value.split("=", 1)
        if not kid.strip() or not key_id.strip():
            raise SystemExit(f"--kms-key invalide : {value!r}")
        keys[kid.strip()] = key_id.strip()
    return keys


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--region", required=True)
    parser.add_argument("--profile", default="",
                        help="profil AWS autorisé (défaut : POLYRISK_EVIDENCE_PROFILE)")
    parser.add_argument("--kms-key", action="append", default=[],
                        help="KID=ARN/ID KMS, répétable")
    parser.add_argument("--bucket", required=True)
    parser.add_argument("--rds-dsn", default="")
    parser.add_argument("--probe-delete", action="store_true")
    parser.add_argument("--output", default="aws_evidence.json")
    args = parser.parse_args(argv)

    keys = _parse_keys(args.kms_key)
    if not keys:
        print("ERREUR: au moins un --kms-key est requis", file=sys.stderr)
        return 2
    try:
        import boto3  # noqa: PLC0415 - outil d'audit hors paquet applicatif
    except ImportError:
        print("ERREUR: boto3 est requis sur la machine d'audit", file=sys.stderr)
        return 2
    profile = args.profile or __import__("os").environ.get("POLYRISK_EVIDENCE_PROFILE", "")
    try:
        base_session = boto3.session.Session(profile_name=profile or None)
        if not base_session.get_credentials():
            print("ERREUR: aucun identifiant AWS actif (aucune preuve collectée)",
                  file=sys.stderr)
            return 2
    except Exception as exc:  # noqa: BLE001 - profil inconnu / SSO non connecté
        print(f"ERREUR: profil AWS inutilisable ({type(exc).__name__}), "
              "aucune preuve collectée", file=sys.stderr)
        return 2

    session = boto3.session.Session(
        profile_name=profile or None, region_name=args.region
    )
    report = build_report(
        region=args.region,
        keys=keys,
        bucket=args.bucket,
        probe_delete=args.probe_delete,
        kms=session.client("kms"),
        s3=session.client("s3"),
        cloudtrail=session.client("cloudtrail"),
        sts=session.client("sts"),
        db_probe=_db_probe(args.rds_dsn) if args.rds_dsn else None,
    )
    text = json.dumps(report, indent=2, sort_keys=True, ensure_ascii=False)
    with open(args.output, "w", encoding="utf-8") as handle:
        handle.write(text + "\n")
    print(f"{report['summary']['verdict']}: {report['summary']['ok']}/"
          f"{report['summary']['total']} contrôles OK — {args.output}")
    return 0 if report["summary"]["verdict"] == "PASS" else 1


if __name__ == "__main__":
    raise SystemExit(main())
