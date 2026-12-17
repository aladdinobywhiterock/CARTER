"""JWT PS256 backed by AWS KMS asymmetric SIGN_VERIFY keys.

Private key material never leaves KMS. Public keys are loaded from GetPublicKey
and cached by key id; rotation is explicit through a key-id ring (KMS automatic
rotation is not supported for asymmetric keys).
"""
from __future__ import annotations

import base64
import json
import re
import secrets
import time
from typing import Iterable, Mapping

from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding, rsa

ISSUER = "polyrisk-api"
ALG = "PS256"
KNOWN_ROLES = frozenset({"viewer", "analyst", "admin"})
_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:@-]{0,63}$")


class KMSAuthError(Exception):
    """Authentication/configuration failure safe to expose as a generic 401/500."""


def _b64e(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


def _b64d(value: str) -> bytes:
    return base64.urlsafe_b64decode((value + "=" * (-len(value) % 4)).encode("ascii"))


def _json_segment(value: dict) -> str:
    return _b64e(json.dumps(value, separators=(",", ":"), sort_keys=True).encode())


KEY_RING_ENV = "POLYRISK_KMS_KEY_RING"
ACTIVE_KID_ENV = "POLYRISK_KMS_ACTIVE_KID"


def keyring_from_env(client, environ: Mapping[str, str] | None = None):
    """Construit l'anneau depuis la configuration de déploiement.

    ``POLYRISK_KMS_KEY_RING`` est un objet JSON ``{"kid": "arn/ou id KMS"}`` et
    ``POLYRISK_KMS_ACTIVE_KID`` désigne la clé de signature. Aucune clé n'est
    inventée et aucun matériel de clé n'est lu : seules les références KMS sont
    transmises. Une configuration absente ou illisible refuse le démarrage.
    """
    import os

    env = os.environ if environ is None else environ
    raw = env.get(KEY_RING_ENV)
    active_kid = env.get(ACTIVE_KID_ENV)
    if not raw:
        raise KMSAuthError(f"{KEY_RING_ENV} absent")
    try:
        parsed = json.loads(raw)
    except (TypeError, ValueError) as exc:
        raise KMSAuthError(f"{KEY_RING_ENV} illisible") from exc
    if not isinstance(parsed, dict) or not all(
        isinstance(k, str) and isinstance(v, str) for k, v in parsed.items()
    ):
        raise KMSAuthError(f"{KEY_RING_ENV} doit être un objet JSON kid -> identifiant KMS")
    if not isinstance(active_kid, str) or not active_kid:
        raise KMSAuthError(f"{ACTIVE_KID_ENV} absent")
    return KMSJWTKeyRing(client=client, keys=parsed, active_kid=active_kid)


class KMSJWTKeyRing:
    """KMS signer and local PS256 verifier with explicit overlap for rotation.

    keys maps stable JWT kid values to KMS key ARNs/IDs. active_kid is used for
    signing; all configured keys remain valid for verification until retired.
    Retirer une clé du anneau révoque immédiatement ses jetons (aucun repli HS256).
    """

    def __init__(self, *, client, keys: Mapping[str, str], active_kid: str):
        if not keys or active_kid not in keys:
            raise KMSAuthError("active KMS key is not in key ring")
        if any(not isinstance(k, str) or not k or not isinstance(v, str) or not v for k, v in keys.items()):
            raise KMSAuthError("invalid KMS key ring")
        self._client = client
        self._keys = dict(keys)
        self._active_kid = active_kid
        self._public_keys = {}
        for kid, key_id in self._keys.items():
            try:
                metadata = client.describe_key(KeyId=key_id)["KeyMetadata"]
                if metadata.get("KeyUsage") != "SIGN_VERIFY" or metadata.get("KeySpec") not in {
                    "RSA_2048", "RSA_3072", "RSA_4096"
                }:
                    raise ValueError("key spec")
                der = client.get_public_key(KeyId=key_id)["PublicKey"]
                public_key = serialization.load_der_public_key(der)
                if not isinstance(public_key, rsa.RSAPublicKey):
                    raise ValueError("public key type")
            except KMSAuthError:
                raise
            except Exception as exc:
                # KMS indisponible / clé révoquée ou supprimée : échec fermé,
                # sans exposer l'identifiant KMS ni de matériel de clé.
                raise KMSAuthError("KMS key ring unavailable") from exc
            self._public_keys[kid] = public_key

    def issue_token(
        self, subject: str, tenant: str, roles: Iterable[str], *,
        ttl_s: int = 900, now: int | None = None, jti: str | None = None,
    ) -> str:
        if not _NAME.fullmatch(subject or "") or not _NAME.fullmatch(tenant or ""):
            raise KMSAuthError("invalid subject or tenant")
        role_set = set(roles)
        if not role_set or not role_set <= KNOWN_ROLES:
            raise KMSAuthError("invalid roles")
        if isinstance(ttl_s, bool) or not isinstance(ttl_s, int) or not 0 < ttl_s <= 86400:
            raise KMSAuthError("invalid token lifetime")
        issued = int(time.time() if now is None else now)
        kid = self._active_kid
        header = {"alg": ALG, "typ": "JWT", "kid": kid}
        payload = {
            "iss": ISSUER, "sub": subject, "tenant": tenant,
            "roles": sorted(role_set), "iat": issued, "exp": issued + ttl_s,
            "jti": jti or secrets.token_hex(12),
        }
        signing = (_json_segment(header) + "." + _json_segment(payload))
        try:
            result = self._client.sign(
                KeyId=self._keys[kid], Message=signing.encode("ascii"),
                MessageType="RAW", SigningAlgorithm="RSASSA_PSS_SHA_256",
            )
        except Exception as exc:
            raise KMSAuthError("KMS signing unavailable") from exc
        return signing + "." + _b64e(result["Signature"])

    def verify_token(self, token: str, *, now: int | None = None, leeway_s: int = 0):
        from api.auth import AuthError, Principal

        try:
            parts = token.split(".")
            if len(parts) != 3:
                raise ValueError("format")
            header = json.loads(_b64d(parts[0]))
            payload = json.loads(_b64d(parts[1]))
            signature = _b64d(parts[2])
            if not isinstance(header, dict) or header.get("alg") != ALG or header.get("typ") != "JWT":
                raise ValueError("algorithm")
            kid = header.get("kid")
            if not isinstance(kid, str) or kid not in self._public_keys:
                raise ValueError("unknown kid")
            self._public_keys[kid].verify(
                signature, (parts[0] + "." + parts[1]).encode("ascii"),
                padding.PSS(mgf=padding.MGF1(hashes.SHA256()), salt_length=hashes.SHA256().digest_size),
                hashes.SHA256(),
            )
            if not isinstance(payload, dict) or payload.get("iss") != ISSUER:
                raise ValueError("issuer")
            current = int(time.time() if now is None else now)
            iat, exp = payload.get("iat"), payload.get("exp")
            if (isinstance(iat, bool) or isinstance(exp, bool) or not isinstance(iat, int)
                    or not isinstance(exp, int) or iat > current + 30 or exp <= iat
                    or current > exp + leeway_s):
                raise ValueError("time")
            subject, tenant, roles, token_id = (
                payload.get("sub"), payload.get("tenant"), payload.get("roles"), payload.get("jti")
            )
            if not isinstance(subject, str) or not _NAME.fullmatch(subject):
                raise ValueError("subject")
            if not isinstance(tenant, str) or not _NAME.fullmatch(tenant):
                raise ValueError("tenant")
            if (not isinstance(roles, list) or not roles
                    or not all(isinstance(role, str) for role in roles)
                    or not set(roles) <= KNOWN_ROLES or len(set(roles)) != len(roles)):
                raise ValueError("roles")
            if not isinstance(token_id, str) or not token_id:
                raise ValueError("jti")
            return Principal(subject, tenant, frozenset(roles), token_id)
        except AuthError:
            raise
        except Exception as exc:
            raise AuthError("unauthenticated", "jeton KMS invalide") from exc
