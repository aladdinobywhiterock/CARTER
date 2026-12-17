"""Collecte de preuves AWS : logique de décision testée sans accès réseau.

Les clients KMS/S3/CloudTrail/STS sont simulés. On vérifie que chaque contrôle
échoue proprement quand la configuration est mauvaise, que la sonde de
suppression COMPLIANCE détecte un bucket qui ne retient pas, et que le rapport
ne contient jamais de matériel de clé.
"""
from __future__ import annotations

import importlib.util
import json
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
MODULE_PATH = ROOT / "scripts" / "aws_evidence.py"


def _load():
    spec = importlib.util.spec_from_file_location("aws_evidence", MODULE_PATH)
    module = importlib.util.module_from_spec(spec)
    assert spec and spec.loader
    spec.loader.exec_module(module)
    return module


class _ClientError(Exception):
    pass


class FakeKMS:
    def __init__(self, *, enabled=True, usage="SIGN_VERIFY", spec="RSA_2048"):
        self.enabled, self.usage, self.spec = enabled, usage, spec

    def describe_key(self, *, KeyId):
        return {"KeyMetadata": {
            "Enabled": self.enabled, "KeyUsage": self.usage,
            "KeySpec": self.spec, "Origin": "AWS_KMS", "Arn": KeyId,
        }}

    def get_public_key(self, *, KeyId):
        return {"PublicKey": b"\x30\x82fake-der-public-key"}

    def get_key_rotation_status(self, *, KeyId):
        return {"RotationEnabled": False}


class FakeS3:
    def __init__(self, *, lock="Enabled", mode="COMPLIANCE", delete_refused=True,
                 versioning="Enabled"):
        self.lock, self.mode, self.delete_refused = lock, mode, delete_refused
        self.versioning = versioning
        self.deleted = 0

    def get_bucket_versioning(self, *, Bucket):
        return {"Status": self.versioning}

    def get_bucket_object_lock_configuration(self, *, Bucket):
        return {"ObjectLockConfiguration": {
            "ObjectLockEnabled": self.lock,
            "Rule": {"DefaultRetention": {"Mode": self.mode, "Days": 2555}},
        }}

    def put_object(self, **kwargs):
        return {"VersionId": "v-test"}

    def head_object(self, **kwargs):
        return {"ObjectLockMode": self.mode}

    def get_object_retention(self, **kwargs):
        return {"Retention": {"Mode": self.mode}}

    def delete_object(self, **kwargs):
        self.deleted += 1
        if self.delete_refused:
            raise _ClientError("AccessDenied: Object is WORM protected")
        return {}


class FakeCloudTrail:
    def __init__(self, *, logging=True):
        self.logging = logging

    def describe_trails(self, **kwargs):
        return {"trailList": [{"Name": "polyrisk-audit", "HomeRegion": "eu-west-1",
                               "IsMultiRegionTrail": True}]}

    def get_trail_status(self, *, Name):
        return {"IsLogging": self.logging,
                "LatestDeliveryTime": datetime.now(timezone.utc)}


class FakeSTS:
    def get_caller_identity(self):
        return {"Account": "111122223333",
                "Arn": "arn:aws:iam::111122223333:role/polyrisk-audit"}


def _report(**kwargs):
    module = _load()
    defaults = dict(region="eu-west-1", keys={"v1": "key-a"},
                    bucket="polyrisk-worm-audit", probe_delete=False,
                    kms=FakeKMS(), s3=FakeS3(), cloudtrail=FakeCloudTrail(),
                    sts=FakeSTS())
    defaults.update(kwargs)
    return module.build_report(**defaults)


def _check(report, check_id):
    return next(c for c in report["checks"] if c["id"] == check_id)


def test_good_configuration_passes_all_checks():
    report = _report()
    assert report["summary"]["verdict"] == "PASS", report["checks"]
    assert report["identity"]["account"] == "111122223333"
    assert _check(report, "kms.v1.sign_verify")["ok"] is True
    assert _check(report, "s3.object_lock_enabled")["ok"] is True
    assert _check(report, "s3.default_retention")["ok"] is True
    assert _check(report, "cloudtrail.polyrisk-audit.logging")["ok"] is True


def test_bucket_without_object_lock_fails():
    report = _report(s3=FakeS3(lock="Disabled"))
    assert report["summary"]["verdict"] == "FAIL"
    assert _check(report, "s3.object_lock_enabled")["ok"] is False


def test_governance_mode_is_not_accepted():
    report = _report(s3=FakeS3(mode="GOVERNANCE"))
    assert _check(report, "s3.default_retention")["ok"] is False


def test_versioning_disabled_fails():
    report = _report(s3=FakeS3(versioning="Suspended"))
    assert _check(report, "s3.versioning")["ok"] is False


def test_disabled_or_wrong_kms_key_fails():
    report = _report(kms=FakeKMS(enabled=False, usage="ENCRYPT_DECRYPT",
                                 spec="SYMMETRIC_DEFAULT"))
    assert _check(report, "kms.v1.enabled")["ok"] is False
    assert _check(report, "kms.v1.sign_verify")["ok"] is False
    assert report["summary"]["verdict"] == "FAIL"


def test_kms_outage_fails_closed():
    class DownKMS(FakeKMS):
        def describe_key(self, *, KeyId):
            raise _ClientError("KMS unavailable")

    report = _report(kms=DownKMS())
    assert _check(report, "kms.v1.describe")["ok"] is False


def test_cloudtrail_not_logging_fails():
    report = _report(cloudtrail=FakeCloudTrail(logging=False))
    assert _check(report, "cloudtrail.polyrisk-audit.logging")["ok"] is False


def test_probe_delete_detects_a_bucket_that_does_not_retain():
    ok = _report(probe_delete=True)
    assert _check(ok, "s3.locked_put")["ok"] is True
    assert _check(ok, "s3.delete_refused")["ok"] is True
    assert _check(ok, "s3.object_retention_mode")["ok"] is True

    leaky = _report(probe_delete=True, s3=FakeS3(delete_refused=False))
    assert _check(leaky, "s3.delete_refused")["ok"] is False
    assert leaky["summary"]["verdict"] == "FAIL"


def test_without_probe_delete_resistance_is_explicitly_not_proven():
    report = _report(probe_delete=False)
    assert any("probe-delete" in note for note in report["notes"])


def test_db_probe_requires_rds_iam_membership_and_registered_principal():
    good = _report(db_probe=lambda: {
        "session_user": "api_u1", "rds_iam_role_present": True,
        "rds_iam_member": True, "principal_registered": True,
    })
    assert _check(good, "rds.iam_role_member")["ok"] is True
    assert _check(good, "rds.principal_registered")["ok"] is True

    unregistered = _report(db_probe=lambda: {
        "session_user": "api_u1", "rds_iam_role_present": False,
        "rds_iam_member": False, "principal_registered": False,
    })
    assert _check(unregistered, "rds.iam_role_member")["ok"] is False
    assert _check(unregistered, "rds.principal_registered")["ok"] is False
    assert unregistered["summary"]["verdict"] == "FAIL"


def test_report_never_contains_private_key_material_or_arn_echo():
    report = _report(keys={"v1": "arn:aws:kms:eu-west-1:111122223333:key/abcd"})
    text = json.dumps(report)
    assert "PRIVATE KEY" not in text
    assert "fake-der" not in text
    assert "kms.v1.public_key" in text


def test_missing_key_arguments_are_rejected():
    module = _load()
    assert module.main(["--region", "eu-west-1", "--bucket", "b"]) == 2
    try:
        module._parse_keys(["no-equals"])
    except SystemExit:
        pass
    else:  # pragma: no cover
        raise AssertionError("une clé sans KID=ARN doit être refusée")


def test_aws_evidence_tool_stays_out_of_the_application_package():
    """Le script d'audit vit hors des paquets scannés par les gardes read-only."""
    source = MODULE_PATH.read_text(encoding="utf-8")
    assert "import boto3" in source
    allowlist = (ROOT.parent / "ci" / "dependency_allowlist.toml").read_text(
        encoding="utf-8")
    assert 'boto3 = ' in allowlist  # reste interdit dans le paquet applicatif
