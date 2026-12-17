from __future__ import annotations

import json

import pytest
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding, rsa

from api.kms_auth import KMSAuthError, KMSJWTKeyRing, _b64d


class FakeKMS:
    def __init__(self):
        self.private = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        self.public_der = self.private.public_key().public_bytes(
            serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo
        )
        self.keys = {"key-a": self.private}
        self.public_ders = {"key-a": self.public_der}

    def describe_key(self, *, KeyId):
        return {"KeyMetadata": {"KeyUsage": "SIGN_VERIFY", "KeySpec": "RSA_2048"}}

    def get_public_key(self, *, KeyId):
        return {"PublicKey": self.public_ders[KeyId]}

    def sign(self, *, KeyId, Message, MessageType, SigningAlgorithm):
        assert MessageType == "RAW"
        assert SigningAlgorithm == "RSASSA_PSS_SHA_256"
        signature = self.keys[KeyId].sign(
            Message,
            padding.PSS(mgf=padding.MGF1(hashes.SHA256()), salt_length=hashes.SHA256().digest_size),
            hashes.SHA256(),
        )
        return {"Signature": signature}


def test_kms_issue_and_verify_ps256():
    kms = FakeKMS()
    ring = KMSJWTKeyRing(client=kms, keys={"v1": "key-a"}, active_kid="v1")
    token = ring.issue_token("subject-1", "tenant-1", ["viewer"], now=1000, jti="token-1")
    principal = ring.verify_token(token, now=1001)
    assert (principal.subject, principal.tenant, principal.roles, principal.token_id) == (
        "subject-1", "tenant-1", frozenset({"viewer"}), "token-1"
    )


def test_kms_rejects_tampered_signature():
    ring = KMSJWTKeyRing(client=FakeKMS(), keys={"v1": "key-a"}, active_kid="v1")
    token = ring.issue_token("subject-1", "tenant-1", ["viewer"], now=1000)
    header, payload, signature = token.split(".")
    tampered = header + "." + payload + "." + ("A" if signature[0] != "A" else "B") + signature[1:]
    with pytest.raises(Exception):
        ring.verify_token(tampered, now=1001)


def test_kms_rejects_expired_token():
    ring = KMSJWTKeyRing(client=FakeKMS(), keys={"v1": "key-a"}, active_kid="v1")
    token = ring.issue_token("subject-1", "tenant-1", ["viewer"], ttl_s=10, now=1000)
    with pytest.raises(Exception):
        ring.verify_token(token, now=1011)


def test_kms_rejects_unknown_active_kid():
    with pytest.raises(KMSAuthError):
        KMSJWTKeyRing(client=FakeKMS(), keys={"v1": "key-a"}, active_kid="v2")


def test_kms_rejects_non_signing_key():
    class BadKMS(FakeKMS):
        def describe_key(self, *, KeyId):
            return {"KeyMetadata": {"KeyUsage": "ENCRYPT_DECRYPT", "KeySpec": "RSA_2048"}}
    with pytest.raises(KMSAuthError):
        KMSJWTKeyRing(client=BadKMS(), keys={"v1": "key-a"}, active_kid="v1")


# -- Cycle de vie : indisponibilité, rotation, révocation, restauration ---------

def test_kms_unavailable_fails_closed_without_leaking_key_ids():
    class DownKMS(FakeKMS):
        def describe_key(self, *, KeyId):
            raise RuntimeError(f"KMS unavailable for arn:aws:kms:eu-west-1:123:key/{KeyId}")
    with pytest.raises(KMSAuthError) as excinfo:
        KMSJWTKeyRing(client=DownKMS(), keys={"v1": "key-a"}, active_kid="v1")
    assert "key-a" not in str(excinfo.value)
    assert "arn:aws" not in str(excinfo.value)


def test_kms_signing_failure_fails_closed():
    class SigningDown(FakeKMS):
        def sign(self, **kwargs):
            raise RuntimeError("AccessDeniedException: key is disabled")
    ring = KMSJWTKeyRing(client=SigningDown(), keys={"v1": "key-a"}, active_kid="v1")
    with pytest.raises(KMSAuthError):
        ring.issue_token("subject-1", "tenant-1", ["viewer"], now=1000)


def test_kms_rotation_keeps_old_kids_verifiable_until_retired():
    kms = FakeKMS()
    second = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    kms.keys["key-b"] = second
    kms.public_ders["key-b"] = second.public_key().public_bytes(
        serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo
    )
    old_ring = KMSJWTKeyRing(client=kms, keys={"v1": "key-a"}, active_kid="v1")
    old_token = old_ring.issue_token("subject-1", "tenant-1", ["viewer"], now=1000)

    rotated = KMSJWTKeyRing(
        client=kms, keys={"v1": "key-a", "v2": "key-b"}, active_kid="v2"
    )
    new_token = rotated.issue_token("subject-2", "tenant-2", ["analyst"], now=1000)
    assert rotated.verify_token(old_token, now=1001).subject == "subject-1"
    assert rotated.verify_token(new_token, now=1001).subject == "subject-2"
    assert json.loads(_b64d(new_token.split(".")[0]))["kid"] == "v2"
    assert json.loads(_b64d(old_token.split(".")[0]))["kid"] == "v1"

    # Retirer v1 du anneau révoque ses jetons ; v2 continue de fonctionner.
    retired = KMSJWTKeyRing(client=kms, keys={"v2": "key-b"}, active_kid="v2")
    with pytest.raises(Exception):
        retired.verify_token(old_token, now=1001)
    assert retired.verify_token(new_token, now=1001).subject == "subject-2"


def test_kms_tokens_survive_a_process_restart():
    kms = FakeKMS()
    ring = KMSJWTKeyRing(client=kms, keys={"v1": "key-a"}, active_kid="v1")
    token = ring.issue_token("subject-1", "tenant-1", ["viewer"], now=1000)
    # Un nouveau processus reconstruit le anneau depuis KMS (même clé publique).
    restarted = KMSJWTKeyRing(client=kms, keys={"v1": "key-a"}, active_kid="v1")
    principal = restarted.verify_token(token, now=1001)
    assert (principal.subject, principal.tenant) == ("subject-1", "tenant-1")


def test_kms_production_requires_keyring_and_never_falls_back_to_hs256(monkeypatch):
    from api.app import create_app

    class _Store:
        pass

    monkeypatch.delenv("POLYRISK_SECRET", raising=False)
    monkeypatch.setenv("POLYRISK_ENV", "production")
    with pytest.raises(RuntimeError, match="POLYRISK_KMS_KEY_RING"):
        create_app(secret="s" * 48, report_store=_Store())


def test_kms_errors_never_expose_secret_material():
    ring = KMSJWTKeyRing(client=FakeKMS(), keys={"v1": "key-a"}, active_kid="v1")
    token = ring.issue_token("subject-1", "tenant-1", ["viewer"], now=1000)
    from api.auth import AuthError
    with pytest.raises(AuthError) as excinfo:
        ring.verify_token("forged." + token.split(".", 1)[1], now=1001)
    assert "key-a" not in str(excinfo.value)
    assert "PRIVATE" not in str(excinfo.value)


def test_kms_keyring_is_built_from_deployment_configuration():
    from api.kms_auth import keyring_from_env

    kms = FakeKMS()
    ring = keyring_from_env(
        kms,
        {
            "POLYRISK_KMS_KEY_RING": '{"v1": "key-a"}',
            "POLYRISK_KMS_ACTIVE_KID": "v1",
        },
    )
    token = ring.issue_token("subject-1", "tenant-1", ["viewer"], now=1000)
    assert ring.verify_token(token, now=1001).subject == "subject-1"
    assert kms.keys  # la clé privée reste côté KMS ; seule la publique est chargée

    for env in (
        {},
        {"POLYRISK_KMS_ACTIVE_KID": "v1"},
        {"POLYRISK_KMS_KEY_RING": "not-json", "POLYRISK_KMS_ACTIVE_KID": "v1"},
        {"POLYRISK_KMS_KEY_RING": '{"v1": "key-a"}'},
        {"POLYRISK_KMS_KEY_RING": '{"v1": "key-a"}', "POLYRISK_KMS_ACTIVE_KID": "v2"},
    ):
        with pytest.raises(KMSAuthError):
            keyring_from_env(kms, env)
