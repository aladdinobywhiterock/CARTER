"""Contrat de la politique IAM de collecte des preuves AWS.

La politique demandée pour l'audit doit couvrir exactement les appels du
collecteur et de la sonde, sans écriture générale sur le bucket ni plein accès
KMS.
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
REPO = ROOT.parent
POLICY = REPO / "ci" / "aws_evidence_iam_policy.json"
COLLECTOR = ROOT / "scripts" / "aws_evidence.py"
PUBLISHER = ROOT / "scripts" / "worm_publish.py"


def _policy() -> dict:
    return json.loads(POLICY.read_text(encoding="utf-8"))


def _actions() -> set[str]:
    return {action for statement in _policy()["Statement"]
            for action in statement.get("Action", [])}


def test_policy_covers_every_collector_call():
    actions = _actions()
    required = {
        "sts:GetCallerIdentity",
        "kms:DescribeKey", "kms:GetPublicKey", "kms:GetKeyRotationStatus",
        "s3:GetBucketVersioning", "s3:GetBucketObjectLockConfiguration",
        "s3:GetObjectRetention", "s3:GetObjectVersion",
        "cloudtrail:DescribeTrails", "cloudtrail:GetTrailStatus",
        "s3:PutObject", "s3:DeleteObjectVersion",
    }
    assert required <= actions, sorted(required - actions)


def test_probe_actions_are_limited_to_the_evidence_prefix():
    probe = next(statement for statement in _policy()["Statement"]
                 if statement["Sid"] == "PolyriskEvidenceProbe")
    assert probe["Resource"] == "arn:aws:s3:::REPLACE_WITH_BUCKET/evidence/*"
    assert set(probe["Action"]) <= {"s3:PutObject", "s3:PutObjectRetention",
                                    "s3:DeleteObjectVersion"}


def test_policy_grants_no_general_bucket_write_or_delete():
    actions = _actions()
    assert "s3:DeleteObject" not in actions and "s3:PutObjectAcl" not in actions
    for statement in _policy()["Statement"]:
        assert not any(action.endswith(":*") for action in statement["Action"])
    assert "s3:PutObject" in actions
    # KMS n'accorde que la signature, jamais le déchiffrement ni la suppression.
    assert "kms:Decrypt" not in actions and "kms:ScheduleKeyDeletion" not in actions


def test_policy_has_no_baked_in_real_bucket_or_account():
    text = POLICY.read_text(encoding="utf-8")
    assert "REPLACE_WITH_BUCKET" in text
    assert "REPLACE_WITH_ACCOUNT" in text
    assert "arn:aws:s3:::" in text


def test_access_request_matches_the_policy_and_never_asks_for_secret_keys():
    request = (ROOT / "AWS_ACCESS_REQUEST_v0.6.6.md").read_text(encoding="utf-8")
    for required in ("Région AWS", "Bucket S3", "KMS", "CloudTrail", "RDS",
                     "ci/aws_evidence_iam_policy.json", "aws_evidence.json"):
        assert required in request, required
    lowered = request.lower()
    assert "aucune clé secrète" in lowered or "pas de clé secrète" in lowered


def test_documented_commands_use_the_real_script_names():
    text = (ROOT / "AWS_ACCESS_REQUEST_v0.6.6.md").read_text(encoding="utf-8")
    assert "scripts/aws_evidence.py" in text
    assert COLLECTOR.is_file() and PUBLISHER.is_file()
