"""Déploiement de l'API : anneau KMS injecté au démarrage, refus sans clé.

Simule un client KMS et un magasin de rapports en mémoire : on prouve que le
point d'entrée de déploiement construit l'anneau depuis l'environnement, que
la production sans anneau est refusée, et qu'un jeton PS256 émis par KMS est
accepté par l'application alors qu'un jeton HS256 de développement ne l'est pas.
"""
from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding, rsa

ROOT = Path(__file__).resolve().parents[2]
MODULE_PATH = ROOT / "scripts" / "serve_api.py"


def _load():
    spec = importlib.util.spec_from_file_location("serve_api", MODULE_PATH)
    module = importlib.util.module_from_spec(spec)
    assert spec and spec.loader
    spec.loader.exec_module(module)
    return module


class FakeKMS:
    def __init__(self):
        self.private = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        self.der = self.private.public_key().public_bytes(
            serialization.Encoding.DER,
            serialization.PublicFormat.SubjectPublicKeyInfo,
        )

    def describe_key(self, *, KeyId):
        return {"KeyMetadata": {"KeyUsage": "SIGN_VERIFY", "KeySpec": "RSA_2048"}}

    def get_public_key(self, *, KeyId):
        return {"PublicKey": self.der}

    def sign(self, *, KeyId, Message, MessageType, SigningAlgorithm):
        return {"Signature": self.private.sign(
            Message,
            padding.PSS(mgf=padding.MGF1(hashes.SHA256()),
                        salt_length=hashes.SHA256().digest_size),
            hashes.SHA256(),
        )}


class _Store:
    pass


def _env(**overrides):
    env = {
        "POLYRISK_KMS_KEY_RING": '{"v1": "key-a"}',
        "POLYRISK_KMS_ACTIVE_KID": "v1",
    }
    env.update(overrides)
    return env


def test_deployment_entry_builds_the_kms_keyring_from_the_environment():
    module = _load()
    app = module.build_app(client=FakeKMS(), environ=_env())
    assert app.state.kms_keyring is not None
    assert app.state.secret is None


def test_production_without_keyring_is_refused_at_startup(monkeypatch):
    module = _load()
    from api import app as app_module

    monkeypatch.setenv("POLYRISK_ENV", "production")
    monkeypatch.delenv("POLYRISK_KMS_KEY_RING", raising=False)
    monkeypatch.delenv("POLYRISK_KMS_ACTIVE_KID", raising=False)
    monkeypatch.delenv("POLYRISK_SECRET", raising=False)
    monkeypatch.setattr(app_module, "_default_store", lambda: _Store())
    with pytest.raises(Exception, match="POLYRISK_KMS_KEY_RING"):
        module.build_app(client=FakeKMS(), environ={
            "POLYRISK_ENV": "production",
            "POLYRISK_KMS_KEY_RING": "",
        })


def test_production_refuses_to_boot_without_any_kms_key_ring():
    module = _load()
    from api import app as app_module

    monkeypatch = pytest.MonkeyPatch()
    try:
        monkeypatch.setattr(app_module, "_default_store", lambda: _Store())
        monkeypatch.setenv("POLYRISK_ENV", "production")
        with pytest.raises(Exception, match="POLYRISK_KMS_KEY_RING"):
            module.build_app(client=FakeKMS(), environ={"POLYRISK_ENV": "production"})
    finally:
        monkeypatch.undo()


def test_kms_issued_token_is_accepted_and_dev_hs256_token_is_rejected():
    module = _load()
    from fastapi.testclient import TestClient
    from api.auth import issue_token
    from api.kms_auth import KMSJWTKeyRing

    kms = FakeKMS()
    ring = KMSJWTKeyRing(client=kms, keys={"v1": "key-a"}, active_kid="v1")
    app = module.build_app(client=kms, environ=_env())
    client = TestClient(app)
    ps256 = ring.issue_token("user-1", "tenant-a", ["viewer"])
    response = client.get(
        "/v1/markets/probe/rules",
        headers={"Authorization": f"Bearer {ps256}"},
    )
    assert response.status_code != 401, response.text
    hs256 = issue_token("s" * 48, "user-1", "tenant-a", ["viewer"])
    response = client.get(
        "/v1/markets/probe/rules",
        headers={"Authorization": f"Bearer {hs256}"},
    )
    assert response.status_code == 401


def test_no_kms_configuration_in_development_keeps_the_test_secret():
    module = _load()
    app = module.build_app(client=FakeKMS(), environ={"POLYRISK_SECRET": "s" * 48})
    assert app.state.kms_keyring is None
