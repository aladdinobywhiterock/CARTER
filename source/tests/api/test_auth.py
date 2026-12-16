"""Authentification HS256 : émission, vérification, refus."""
from __future__ import annotations

import base64
import hashlib
import hmac
import json

import pytest

from api.auth import AuthError, issue_token, verify_token

SECRET = "s" * 40


def _forge(payload: dict, secret: str = SECRET) -> str:
    header = {"alg": "HS256", "typ": "JWT"}
    enc = lambda obj: base64.urlsafe_b64encode(  # noqa: E731
        json.dumps(obj, separators=(",", ":"), sort_keys=True).encode()
    ).rstrip(b"=").decode()
    signing = f"{enc(header)}.{enc(payload)}"
    sig = base64.urlsafe_b64encode(
        hmac.new(secret.encode(), signing.encode(), hashlib.sha256).digest()
    ).rstrip(b"=").decode()
    return f"{signing}.{sig}"


def _payload(**overrides) -> dict:
    base = {
        "iss": "polyrisk-api", "sub": "analyst-1", "tenant": "tenant-a",
        "roles": ["viewer"], "iat": 1_000, "exp": 1_900, "jti": "j-1",
    }
    base.update(overrides)
    return base


def test_roundtrip_carries_subject_tenant_roles() -> None:
    token = issue_token(SECRET, "analyst-1", "tenant-a", ["viewer", "analyst"], now=1_000)
    principal = verify_token(SECRET, token, now=1_100)
    assert (principal.subject, principal.tenant) == ("analyst-1", "tenant-a")
    assert principal.roles == frozenset({"viewer", "analyst"})
    assert principal.has("analyst") and not principal.has("admin")
    assert principal.token_id


def test_token_is_deterministic_for_fixed_claims() -> None:
    first = issue_token(SECRET, "u", "t", ["viewer"], now=1_000, jti="fixed")
    second = issue_token(SECRET, "u", "t", ["viewer"], now=1_000, jti="fixed")
    assert first == second


def test_rejects_short_secret_on_both_paths() -> None:
    with pytest.raises(AuthError) as exc:
        issue_token("short", "u", "t", ["viewer"])
    assert exc.value.code == "server_misconfigured"
    with pytest.raises(AuthError) as exc:
        verify_token("short", "a.b.c")
    assert exc.value.code == "server_misconfigured"


@pytest.mark.parametrize("bad", ["", "a.b", "a.b.c.d", "not-a-token", "...", "a.b.%%%"])
def test_rejects_malformed_tokens(bad: str) -> None:
    with pytest.raises(AuthError) as exc:
        verify_token(SECRET, bad)
    assert exc.value.code == "unauthenticated"


def test_rejects_wrong_signature() -> None:
    token = issue_token(SECRET, "u", "t", ["viewer"], now=1_000)
    head, payload, _sig = token.split(".")
    with pytest.raises(AuthError) as exc:
        verify_token(SECRET, f"{head}.{payload}.{'A' * len(_sig)}")
    assert exc.value.code == "unauthenticated"


def test_rejects_token_signed_with_other_secret() -> None:
    token = issue_token("k" * 40, "u", "t", ["viewer"], now=1_000)
    with pytest.raises(AuthError):
        verify_token(SECRET, token, now=1_000)


def test_rejects_expired_token() -> None:
    token = issue_token(SECRET, "u", "t", ["viewer"], ttl_s=60, now=1_000)
    with pytest.raises(AuthError) as exc:
        verify_token(SECRET, token, now=1_061)
    assert "expiré" in exc.value.message
    assert verify_token(SECRET, token, now=1_061, leeway_s=5).subject == "u"


def test_rejects_wrong_issuer_after_valid_signature() -> None:
    with pytest.raises(AuthError):
        verify_token(SECRET, _forge(_payload(iss="other")), now=1_100)


def test_rejects_unknown_role_after_valid_signature() -> None:
    with pytest.raises(AuthError) as exc:
        verify_token(SECRET, _forge(_payload(roles=["superuser"])), now=1_100)
    assert "rôles" in exc.value.message


def test_rejects_duplicate_roles() -> None:
    with pytest.raises(AuthError):
        verify_token(SECRET, _forge(_payload(roles=["viewer", "viewer"])), now=1_100)


def test_rejects_missing_jti() -> None:
    payload = _payload()
    payload.pop("jti")
    with pytest.raises(AuthError):
        verify_token(SECRET, _forge(payload), now=1_100)


def test_rejects_future_iat_and_inverted_window() -> None:
    with pytest.raises(AuthError):
        verify_token(SECRET, _forge(_payload(iat=5_000, exp=5_100)), now=1_100)
    with pytest.raises(AuthError):
        verify_token(SECRET, _forge(_payload(iat=1_900, exp=1_000)), now=1_100)


def test_issue_token_rejects_bad_inputs() -> None:
    for subject, tenant, roles in [
        ("", "t", ["viewer"]),
        ("u", "", ["viewer"]),
        ("u", "t", []),
        ("u", "t", ["root"]),
        ("bad subject", "t", ["viewer"]),
    ]:
        with pytest.raises(AuthError) as exc:
            issue_token(SECRET, subject, tenant, roles)
        assert exc.value.code == "invalid_token_request"
