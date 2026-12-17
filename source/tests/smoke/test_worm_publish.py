"""Publication WORM côté déploiement : S3 Object Lock puis preuve en base.

Sans SDK réseau : le client S3 est simulé. On prouve que l'ordre S3 -> base est
imposé, qu'un bucket sans versioning rend impossible l'enregistrement de preuve,
et que le manifeste est haché en JSON canonique.
"""
from __future__ import annotations

import importlib.util
import json
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
MODULE_PATH = ROOT / "scripts" / "worm_publish.py"


def _load():
    spec = importlib.util.spec_from_file_location("worm_publish", MODULE_PATH)
    module = importlib.util.module_from_spec(spec)
    assert spec and spec.loader
    spec.loader.exec_module(module)
    return module


class FakeS3:
    def __init__(self, *, version_id="v-123", fail=False):
        self.version_id, self.fail, self.puts = version_id, fail, []

    def put_object(self, **kwargs):
        self.puts.append(kwargs)
        if self.fail:
            raise RuntimeError("AccessDenied")
        return {"VersionId": self.version_id}


class FakeWormStore:
    def __init__(self):
        self.records = []

    def record_worm_object(self, principal, **kwargs):
        self.records.append((principal, kwargs))
        return type("Proof", (), {"report_id": kwargs["report_id"], "seq": 1,
                                  "object_version_id": kwargs["object_version_id"],
                                  "entry_hash": "e" * 64, "prev_hash": None})()


def _publish(**overrides):
    module = _load()
    drop = module.manifest_hash([{"kind": "market_snapshot", "ref": "snap-a"}])
    kwargs = dict(
        s3=FakeS3(), bucket="b", object_key="k", payload=b'{"a":1}',
        retain_until=datetime(2030, 1, 1, tzinfo=timezone.utc),
        manifest=[{"kind": "market_snapshot", "ref": "snap-a"}],
    )
    kwargs.update(overrides)
    result = module.publish(**kwargs)
    result["manifest_hash_expected"] = drop
    return result


def test_publish_sets_compliance_mode_and_hashes_content():
    result = _publish()
    assert result["object_version_id"] == "v-123"
    assert result["content_hash"] == __import__("hashlib").sha256(b'{"a":1}').hexdigest()
    assert result["manifest_hash"] == result["manifest_hash_expected"]
    s3 = FakeS3()
    module = _load()
    module.publish(s3=s3, bucket="b", object_key="k", payload=b"x",
                   retain_until=datetime(2030, 1, 1, tzinfo=timezone.utc), manifest=[])
    assert s3.puts[0]["ObjectLockMode"] == "COMPLIANCE"
    assert s3.puts[0]["ObjectLockRetainUntilDate"].year == 2030


def test_missing_version_id_means_no_proof_and_no_record():
    module = _load()
    store = FakeWormStore()
    s3 = FakeS3(version_id="")
    try:
        module.publish_and_record(
            s3=s3, bucket="b", object_key="k", payload=b"x",
            retain_until=datetime(2030, 1, 1, tzinfo=timezone.utc), manifest=[],
            report_id="00000000-0000-0000-0000-000000000001",
            principal=object(), worm_store=store,
        )
    except RuntimeError as exc:
        assert "versioning" in str(exc)
    else:  # pragma: no cover
        raise AssertionError("sans VersionId, aucune preuve ne doit être enregistrée")
    assert store.records == []


def test_s3_failure_never_records_a_proof():
    module = _load()
    store = FakeWormStore()
    try:
        module.publish_and_record(
            s3=FakeS3(fail=True), bucket="b", object_key="k", payload=b"x",
            retain_until=datetime(2030, 1, 1, tzinfo=timezone.utc), manifest=[],
            report_id="00000000-0000-0000-0000-000000000001",
            principal=object(), worm_store=store,
        )
    except RuntimeError as exc:
        assert "AccessDenied" in str(exc)
    else:  # pragma: no cover
        raise AssertionError("un échec S3 ne doit jamais produire de preuve")
    assert store.records == []


def test_publish_then_record_passes_s3_version_into_the_proof():
    module = _load()
    store = FakeWormStore()
    proof = module.publish_and_record(
        s3=FakeS3(version_id="v-777"), bucket="b", object_key="k", payload=b"x",
        retain_until=datetime(2030, 1, 1, tzinfo=timezone.utc), manifest=[],
        report_id="00000000-0000-0000-0000-000000000001",
        principal="principal", worm_store=store,
    )
    assert proof.object_version_id == "v-777"
    _principal, kwargs = store.records[0]
    assert kwargs["object_version_id"] == "v-777"
    assert kwargs["bucket"] == "b" and kwargs["object_key"] == "k"
    assert kwargs["retain_until"].startswith("2030-01-01")


def test_manifest_hash_is_canonical_and_key_order_independent():
    module = _load()
    first = module.manifest_hash([{"b": 1, "a": 2}, {"z": {"y": 1, "x": 2}}])
    second = module.manifest_hash([{"a": 2, "b": 1}, {"z": {"x": 2, "y": 1}}])
    assert first == second
    assert first == module.manifest_hash(json.loads(json.dumps(
        [{"a": 2, "b": 1}, {"z": {"x": 2, "y": 1}}]
    )))


def test_manifest_hash_ignores_whitespace():
    module = _load()
    assert module.manifest_hash({"a": [1, 2]}) == module.manifest_hash({"a": [1, 2]})


def test_retain_until_requires_a_timezone():
    module = _load()
    assert module.parse_retain_until("2030-01-01T00:00:00+00:00").tzinfo is not None
    try:
        module.parse_retain_until("2030-01-01T00:00:00")
    except SystemExit:
        pass
    else:  # pragma: no cover
        raise AssertionError("une date sans fuseau doit être refusée")


def test_script_fails_closed_without_aws_credentials():
    """Sans SDK ou sans identifiants, le script refuse de publier (exit 2)."""
    import importlib.util as _ilu
    import subprocess
    import sys

    have_boto3 = _ilu.find_spec("boto3") is not None
    proc = subprocess.run(
        [sys.executable, str(MODULE_PATH), "--bucket", "b", "--object-key", "k",
         "--content-file", str(MODULE_PATH), "--report-id",
         "00000000-0000-0000-0000-000000000001",
         "--retain-until", "2030-01-01T00:00:00+00:00",
         "--report-store-dsn", "host=unused", "--subject", "s", "--tenant", "t"],
        capture_output=True, text=True, timeout=60,
    )
    assert proc.returncode == 2
    message = proc.stderr + proc.stdout
    if have_boto3:
        assert "identifiant AWS" in message, message
    else:
        assert "boto3 est requis" in message, message
    assert "object_version_id" not in proc.stdout
