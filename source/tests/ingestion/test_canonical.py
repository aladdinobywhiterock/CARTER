"""Tests de projection, hachage canonique et store content-addressed."""
from __future__ import annotations

import json

import pytest

from ingestion.canonical import (
    ContentStore,
    ProjectionError,
    assert_no_personal,
    canonical_json,
    content_hash,
    find_sensitive_paths,
    is_sensitive_key,
    project,
    project_list,
    request_hash,
)


def test_project_keeps_only_allowed_fields() -> None:
    payload = {"id": "1", "question": "Q", "extra": "x"}
    assert project(payload, ("id", "question")) == {"id": "1", "question": "Q"}


def test_project_does_not_invent_missing_fields() -> None:
    assert project({"id": "1"}, ("id", "question")) == {"id": "1"}


def test_project_list_applies_to_every_item() -> None:
    rows = [{"id": "1", "secret_field": 1}, {"id": "2", "secret_field": 2}]
    assert project_list(rows, ("id",)) == [{"id": "1"}, {"id": "2"}]


def test_canonical_json_is_order_independent() -> None:
    assert canonical_json({"b": 1, "a": 2}) == canonical_json({"a": 2, "b": 1})


def test_canonical_json_rejects_nan() -> None:
    with pytest.raises(ProjectionError):
        canonical_json({"x": float("nan")})


def test_canonical_json_rejects_non_serialisable() -> None:
    with pytest.raises(ProjectionError):
        canonical_json({"x": {1, 2}})


def test_content_hash_matches_manual_sha256() -> None:
    import hashlib

    data = b'{"a":1}'
    assert content_hash(data) == hashlib.sha256(data).hexdigest()
    assert len(content_hash(data)) == 64


@pytest.mark.parametrize("key", ["wallet", "address", "user", "subject_id", "email",
                                 "signature", "secret", "api_key", "private_key"])
def test_sensitive_keys_detected(key: str) -> None:
    assert is_sensitive_key(key)


@pytest.mark.parametrize("key", ["token_id", "token_ids", "asset_id", "clob_token_ids"])
def test_public_token_identifiers_are_not_sensitive(key: str) -> None:
    assert not is_sensitive_key(key)


def test_find_sensitive_paths_nested() -> None:
    payload = {"market": {"id": "1", "owner_wallet": "0xabc"}, "list": [{"email": "a@b.c"}]}
    paths = find_sensitive_paths(payload)
    assert "market.owner_wallet" in paths
    assert "list[0].email" in paths


def test_find_sensitive_paths_detects_address_value() -> None:
    address = "0x" + "a" * 40
    assert find_sensitive_paths({"holder": address}) == ["holder"]


def test_assert_no_personal_raises_on_hit() -> None:
    with pytest.raises(ProjectionError, match="données personnelles"):
        assert_no_personal({"trader": "0xfeed"})


def test_assert_no_personal_accepts_public_market_payload() -> None:
    assert_no_personal({
        "id": "7",
        "question": "Will X happen?",
        "clobTokenIds": ["123", "456"],
        "outcomes": ["Yes", "No"],
    })


def test_request_hash_is_stable_and_param_order_independent() -> None:
    first = request_hash("GET", "clob.polymarket.com", "/book", {"token_id": "1", "limit": "2"})
    second = request_hash("get", "CLOB.polymarket.com", "/book", {"limit": "2", "token_id": "1"})
    assert first == second


def test_request_hash_distinguishes_paths_and_bodies() -> None:
    a = request_hash("GET", "h", "/a")
    b = request_hash("GET", "h", "/b")
    c = request_hash("POST", "h", "/a", body=b"{}")
    assert len({a, b, c}) == 3


def test_store_deduplicates_by_content(tmp_path) -> None:
    store = ContentStore(tmp_path)
    first = store.put(b'{"a":1}')
    second = store.put(b'{"a":1}')
    assert first.content_hash == second.content_hash
    assert len(store.written) == 1
    assert first.payload_bytes == 7


def test_store_roundtrip_and_verify(tmp_path) -> None:
    store = ContentStore(tmp_path)
    stored = store.put(b"payload")
    assert store.get(stored.content_hash) == b"payload"
    assert store.verify(stored.content_hash)


def test_store_detects_tampering(tmp_path) -> None:
    store = ContentStore(tmp_path)
    stored = store.put(b"payload")
    target = tmp_path / stored.uri
    target.write_bytes(b"tampered")
    assert store.verify(stored.content_hash) is False
    with pytest.raises(ProjectionError, match="corrompu"):
        store.get(stored.content_hash)


def test_store_uri_is_relative_and_hashed(tmp_path) -> None:
    store = ContentStore(tmp_path)
    stored = store.put(b"x")
    assert not stored.uri.startswith("/")
    assert stored.uri.endswith(stored.content_hash)
    assert stored.content_type == "application/json"


def test_store_rejects_hash_collision_with_different_content(tmp_path) -> None:
    """Un contenu déjà présent doit être identique, sinon la déduplication mentirait."""
    store = ContentStore(tmp_path)
    stored = store.put(b"original")
    path = tmp_path / stored.uri
    path.write_bytes(b"different")
    # Le chemin existe : `put` doit relire et refuser.
    with pytest.raises(ProjectionError, match="collision ou corruption"):
        store.put(b"original")
