"""Tests du transport : politique appliquée avant tout appel, bornes respectées."""
from __future__ import annotations

import json

import httpx
import pytest

from ingestion.egress import EgressDenied, EgressPolicy, Rule
from ingestion.transport import FetchResult, Transport, TransportError

POLICY = EgressPolicy(rules=(
    Rule(host="gamma-api.polymarket.com", methods=frozenset({"GET"}),
         paths=("/markets", "/markets/*")),
    Rule(host="clob.polymarket.com", methods=frozenset({"GET"}),
         paths=("/book", "/time")),
    Rule(host="polygon-rpc.com", methods=frozenset({"POST"}), paths=("/",),
         jsonrpc_methods=frozenset({"eth_call", "eth_chainId"})),
))


def _client(handler) -> httpx.Client:
    return httpx.Client(transport=httpx.MockTransport(handler), follow_redirects=False)


def _transport(handler, **kwargs) -> Transport:
    kwargs.setdefault("retries", 1)
    return Transport(policy=POLICY, client=_client(handler), **kwargs)


def test_get_json_returns_hashes_and_payload() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"id": "1"}, headers={"content-type": "application/json"})

    with _transport(handler) as transport:
        result = transport.get_json("gamma-api.polymarket.com", "/markets")
    assert result.payload == {"id": "1"}
    assert result.content_hash == result.content_hash.lower()
    assert len(result.content_hash) == 64
    assert result.request_hash != result.content_hash
    assert result.http_status == 200


def test_policy_denied_before_network_call() -> None:
    calls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:  # pragma: no cover
        calls.append(str(request.url))
        return httpx.Response(200, json={})

    with _transport(handler) as transport:
        with pytest.raises(EgressDenied):
            transport.get_json("evil.example.com", "/markets")
    assert calls == []


def test_redirect_refused() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(302, headers={"location": "https://evil.example.com/x"})

    with _transport(handler) as transport:
        with pytest.raises(TransportError, match="redirection refusée"):
            transport.get_json("gamma-api.polymarket.com", "/markets")


def test_non_json_content_type_refused() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=b"<html>", headers={"content-type": "text/html"})

    with _transport(handler) as transport:
        with pytest.raises(TransportError, match="type de contenu refusé"):
            transport.get_json("gamma-api.polymarket.com", "/markets")


def test_invalid_json_refused() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=b"{oops", headers={"content-type": "application/json"})

    with _transport(handler) as transport:
        with pytest.raises(TransportError, match="JSON invalide"):
            transport.get_json("gamma-api.polymarket.com", "/markets")


def test_oversized_response_refused() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"blob": "x" * 2048},
                              headers={"content-type": "application/json"})

    with _transport(handler, max_bytes=512) as transport:
        with pytest.raises(TransportError, match="au-delà de la borne"):
            transport.get_json("gamma-api.polymarket.com", "/markets")


def test_client_error_raised_immediately() -> None:
    attempts: list[int] = []

    def handler(request: httpx.Request) -> httpx.Response:
        attempts.append(1)
        return httpx.Response(404, json={"error": "not found"})

    with _transport(handler, retries=3) as transport:
        with pytest.raises(TransportError, match="statut 404"):
            transport.get_json("gamma-api.polymarket.com", "/markets/1")
    assert len(attempts) == 1


def test_server_error_retried_then_raised() -> None:
    attempts: list[int] = []

    def handler(request: httpx.Request) -> httpx.Response:
        attempts.append(1)
        return httpx.Response(503, json={}, headers={"content-type": "application/json"})

    with _transport(handler, retries=2) as transport:
        with pytest.raises(TransportError, match="statut 503"):
            transport.get_json("gamma-api.polymarket.com", "/markets")
    assert len(attempts) == 2


def test_rpc_unwraps_result() -> None:
    seen: list[dict] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(json.loads(request.content))
        return httpx.Response(200, json={"jsonrpc": "2.0", "id": 1, "result": "0x89"},
                              headers={"content-type": "application/json"})

    with _transport(handler) as transport:
        result = transport.rpc("polygon-rpc.com", "eth_chainId")
    assert result.payload == "0x89"
    assert seen[0]["method"] == "eth_chainId"


def test_rpc_error_payload_raised() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"jsonrpc": "2.0", "id": 1,
                                         "error": {"code": -32000, "message": "boom"}},
                              headers={"content-type": "application/json"})

    with _transport(handler) as transport:
        with pytest.raises(TransportError, match="erreur JSON-RPC"):
            transport.rpc("polygon-rpc.com", "eth_call", [{"to": "0x0"}, "latest"])


def test_rpc_result_missing_raised() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"jsonrpc": "2.0", "id": 1},
                              headers={"content-type": "application/json"})

    with _transport(handler) as transport:
        with pytest.raises(TransportError, match="sans résultat"):
            transport.rpc("polygon-rpc.com", "eth_chainId")


def test_rpc_write_method_denied_before_network() -> None:
    calls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:  # pragma: no cover
        calls.append("called")
        return httpx.Response(200, json={"jsonrpc": "2.0", "id": 1, "result": "0x1"})

    with _transport(handler) as transport:
        with pytest.raises(EgressDenied, match="écriture interdite"):
            transport.rpc("polygon-rpc.com", "eth_sendRawTransaction", ["0xdead"])
    assert calls == []


def test_network_error_retried() -> None:
    attempts: list[int] = []

    def handler(request: httpx.Request) -> httpx.Response:
        attempts.append(1)
        raise httpx.ConnectError("boom")

    with _transport(handler, retries=2) as transport:
        with pytest.raises(TransportError, match="ConnectError"):
            transport.get_json("gamma-api.polymarket.com", "/markets")
    assert len(attempts) == 2


def test_fetch_result_rejects_hash_mismatch() -> None:
    from datetime import datetime, timezone

    with pytest.raises(TransportError, match="hash de contenu incohérent"):
        FetchResult(
            platform="p", endpoint="/x", api_version="v1", host="h", path="/x",
            method="GET", payload={}, raw=b"body", content_hash="0" * 64,
            request_hash="0" * 64, observed_at=datetime.now(timezone.utc),
            http_status=200,
        )



def test_declared_oversized_content_length_rejected_before_body_read() -> None:
    class UnreadableBody(httpx.SyncByteStream):
        def __iter__(self):
            raise AssertionError("response body must not be read")

        def close(self) -> None:
            pass

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            stream=UnreadableBody(),
            headers={
                "content-type": "application/json",
                "content-length": "513",
            },
        )

    with _transport(handler, max_bytes=512) as transport:
        with pytest.raises(TransportError, match="au-delà de la borne"):
            transport.get_json("gamma-api.polymarket.com", "/markets")


@pytest.mark.parametrize("headers", [{}, {"content-length": "1"}])
def test_oversized_stream_rejected_even_without_trustworthy_content_length(headers) -> None:
    class OversizedBody(httpx.SyncByteStream):
        def __iter__(self):
            yield b'{"blob":"'
            yield b"x" * 1024
            yield b'"}'

        def close(self) -> None:
            pass

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            stream=OversizedBody(),
            headers={"content-type": "application/json", **headers},
        )

    with _transport(handler, max_bytes=512) as transport:
        with pytest.raises(TransportError, match="au-delà de la borne"):
            transport.get_json("gamma-api.polymarket.com", "/markets")
