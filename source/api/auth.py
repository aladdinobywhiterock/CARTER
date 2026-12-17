"""Authentification par jeton signé HS256 (implémentation de développement/test).

Le secret doit venir d'un gestionnaire de secrets (KMS/secret manager en production,
DB-06) et n'est jamais journalisé. Le jeton porte le locataire (``tenant``) et les
rôles ; il ne porte aucune adresse wallet. La vérification KMS/HSM réelle et
l'identité externe (OIDC/SIWE) restent hors de ce module.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import re
import secrets
import time
from dataclasses import dataclass
from typing import Iterable

ISSUER = "polyrisk-api"
ALG = "HS256"
KNOWN_ROLES = frozenset({"viewer", "analyst", "admin"})
_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:@-]{0,63}$")


class AuthError(Exception):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code
        self.message = message


@dataclass(frozen=True)
class Principal:
    subject: str
    tenant: str
    roles: frozenset[str]
    token_id: str

    def has(self, role: str) -> bool:
        return role in self.roles


def _b64e(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


def _b64d(text: str) -> bytes:
    padded = text + "=" * (-len(text) % 4)
    return base64.urlsafe_b64decode(padded.encode("ascii"))


def _validate_secret(secret: str) -> bytes:
    if not isinstance(secret, str) or len(secret.encode("utf-8")) < 32:
        raise AuthError("server_misconfigured", "secret API absent ou trop court")
    return secret.encode("utf-8")


def issue_token(secret: str, subject: str, tenant: str, roles: Iterable[str],
                *, ttl_s: int = 900, now: int | None = None, jti: str | None = None) -> str:
    key = _validate_secret(secret)
    if not _NAME.match(subject or "") or not _NAME.match(tenant or ""):
        raise AuthError("invalid_token_request", "subject/tenant invalide")
    role_set = set(roles)
    if not role_set or not role_set <= KNOWN_ROLES:
        raise AuthError("invalid_token_request", "rôle inconnu")
    iat = int(time.time() if now is None else now)
    if isinstance(ttl_s, bool) or not isinstance(ttl_s, int) or not 0 < ttl_s <= 24 * 3600:
        raise AuthError("invalid_token_request", "durée de jeton invalide")
    header = {"alg": ALG, "typ": "JWT"}
    payload = {"iss": ISSUER, "sub": subject, "tenant": tenant, "roles": sorted(role_set),
               "iat": iat, "exp": iat + ttl_s, "jti": jti or secrets.token_hex(12)}
    signing = (_b64e(json.dumps(header, separators=(",", ":"), sort_keys=True).encode("utf-8"))
               + "." + _b64e(json.dumps(payload, separators=(",", ":"), sort_keys=True).encode("utf-8")))
    sig = _b64e(hmac.new(key, signing.encode("ascii"), hashlib.sha256).digest())
    return signing + "." + sig


def verify_token(secret: str, token: str, *, now: int | None = None,
                 leeway_s: int = 0) -> Principal:
    key = _validate_secret(secret)
    try:
        parts = token.split(".")
        if len(parts) != 3:
            raise ValueError("format")
        header = json.loads(_b64d(parts[0]))
        payload = json.loads(_b64d(parts[1]))
        signature = _b64d(parts[2])
    except Exception as exc:  # noqa: BLE001 - toute malformation est un refus
        raise AuthError("unauthenticated", "jeton mal formé") from exc
    if not isinstance(header, dict) or header.get("alg") != ALG or header.get("typ") != "JWT":
        raise AuthError("unauthenticated", "algorithme de jeton refusé")
    signing = (parts[0] + "." + parts[1]).encode("ascii")
    expected = hmac.new(key, signing, hashlib.sha256).digest()
    if not hmac.compare_digest(expected, signature):
        raise AuthError("unauthenticated", "signature de jeton invalide")
    if not isinstance(payload, dict) or payload.get("iss") != ISSUER:
        raise AuthError("unauthenticated", "émetteur de jeton invalide")
    current = int(time.time() if now is None else now)
    iat, exp = payload.get("iat"), payload.get("exp")
    if isinstance(iat, bool) or isinstance(exp, bool) or not isinstance(iat, int) or not isinstance(exp, int):
        raise AuthError("unauthenticated", "horodatage de jeton invalide")
    if iat > current + 30 or exp <= iat:
        raise AuthError("unauthenticated", "fenêtre de validité de jeton invalide")
    if current > exp + leeway_s:
        raise AuthError("unauthenticated", "jeton expiré")
    subject, tenant = payload.get("sub"), payload.get("tenant")
    roles = payload.get("roles")
    if (not isinstance(subject, str) or not isinstance(tenant, str)
            or not _NAME.match(subject) or not _NAME.match(tenant)):
        raise AuthError("unauthenticated", "identité de jeton invalide")
    if (not isinstance(roles, list) or not roles or not all(isinstance(r, str) for r in roles)
            or not set(roles) <= KNOWN_ROLES or len(set(roles)) != len(roles)):
        raise AuthError("unauthenticated", "rôles de jeton invalides")
    token_id = payload.get("jti")
    if not isinstance(token_id, str) or not token_id:
        raise AuthError("unauthenticated", "jti manquant")
    return Principal(subject=subject, tenant=tenant, roles=frozenset(roles), token_id=token_id)
