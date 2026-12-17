from __future__ import annotations

import time

import pytest
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding, rsa

from api.kms_auth import KMSJWTKeyRing, KMSAuthError


class FakeKMS:
    def __init__(self):
        self.private = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        self.public_der = self.private.public_key().public_bytes(
            serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo
        )
        self.keys = {"key-a": self.private}

    def describe_key(self, *, KeyId):
        return {"KeyMetadata": {"KeyUsage": "SIGN_VERIFY", "KeySpec": "RSA_2048"}}

    def get_public_key(self, *, KeyId):
        return {"PublicKey": self.public_der}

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
