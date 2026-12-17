"""Tests des adaptateurs de sources sur réponses figées (aucun appel réseau)."""
from __future__ import annotations

import json
from datetime import datetime, timezone

import httpx
import pytest

from ingestion.canonical import ProjectionError
from ingestion.egress import EgressPolicy, Rule
from ingestion.sources import (
    AdapterError,
    ClobAdapter,
    DataApiAdapter,
    GammaAdapter,
    PolygonRpcAdapter,
)
from ingestion.transport import Transport

POLICY = EgressPolicy(rules=(
    Rule(host="gamma-api.polymarket.com", methods=frozenset({"GET"}),
         paths=("/markets", "/markets/*"), jsonrpc_methods=frozenset()),
    Rule(host="clob.polymarket.com", methods=frozenset({"GET"}),
         paths=("/book", "/midpoint", "/tick-size")),
    Rule(host="data-api.polymarket.com", methods=frozenset({"GET"}), paths=("/positions",)),
    Rule(host="polygon-rpc.com", methods=frozenset({"POST"}), paths=("/",),
         jsonrpc_methods=frozenset({"eth_call", "eth_chainId"})),
))

ADDRESS = "0x" + "a" * 40
CONTRACT = "0x" + "b" * 40

MARKET = {
    "id": "512001",
    "question": "Will the bill pass before June?",
    "conditionId": "0x" + "c" * 64,
    "category": "Politics",
    "startDate": "2026-01-02T00:00:00Z",
    "endDate": "2026-06-30T00:00:00Z",
    "closed": False,
    "archived": False,
    "outcomes": json.dumps(["Yes", "No"]),
    "clobTokenIds": json.dumps(["1001", "1002"]),
    "negRisk": False,
    "resolutionSource": "https://example.gov/roll-call",
    "orderPriceMinTickSize": "0.001",
    "orderMinSize": "5",
}


def _client(handler) -> httpx.Client:
    return httpx.Client(transport=httpx.MockTransport(handler), follow_redirects=False)


def _json(payload, status: int = 200) -> httpx.Response:
    return httpx.Response(status, json=payload,
                          headers={"content-type": "application/json"})


def test_gamma_market_normalises_allowed_fields_only() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return _json([{**MARKET, "someUnknownField": "x"}])

    with Transport(policy=POLICY, client=_client(handler)) as transport:
        record, result = GammaAdapter(transport).market("512001")
    assert record.platform_market_id == "512001"
    assert record.question.startswith("Will the bill")
    assert record.status == "open"
    assert record.token_ids == ("1001", "1002")
    assert record.neg_risk is False
    assert record.exhaustiveness == "unknown"
    assert record.exhaustiveness_evidence is None
    assert float(record.tick_size) == pytest.approx(0.001)
    assert float(record.min_order_size) == pytest.approx(5)
    assert record.opened_at == datetime(2026, 1, 2, tzinfo=timezone.utc)
    assert record.scheduled_end == datetime(2026, 6, 30, tzinfo=timezone.utc)
    assert len(result.content_hash) == 64


def test_gamma_neg_risk_other_sets_exhaustiveness() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return _json({**MARKET, "negRisk": True, "negRiskOther": True})

    with Transport(policy=POLICY, client=_client(handler)) as transport:
        record, _ = GammaAdapter(transport).market("512001")
    assert record.neg_risk is True
    assert record.is_other_outcome is True
    assert record.exhaustiveness == "has_other"
    assert record.exhaustiveness_evidence


def test_gamma_closed_market_status() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return _json({**MARKET, "closed": True})

    with Transport(policy=POLICY, client=_client(handler)) as transport:
        record, _ = GammaAdapter(transport).market("512001")
    assert record.status == "closed"


def test_gamma_rejects_inconsistent_outcomes() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return _json({**MARKET, "outcomes": json.dumps(["Yes", "No", "Maybe"])})

    with Transport(policy=POLICY, client=_client(handler)) as transport:
        with pytest.raises(AdapterError, match="incohérence outcomes"):
            GammaAdapter(transport).market("512001")


def test_gamma_rejects_market_without_token() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return _json({**MARKET, "clobTokenIds": json.dumps([])})

    with Transport(policy=POLICY, client=_client(handler)) as transport:
        with pytest.raises(AdapterError, match="sans token CLOB"):
            GammaAdapter(transport).market("512001")


def test_gamma_rejects_personal_field() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return _json([{**MARKET, "resolutionSource": ADDRESS}])

    with Transport(policy=POLICY, client=_client(handler)) as transport:
        with pytest.raises(ProjectionError, match="données personnelles"):
            GammaAdapter(transport).market("512001")


def test_gamma_list_bounds_validated() -> None:
    def handler(request: httpx.Request) -> httpx.Response:  # pragma: no cover
        return _json([])

    with Transport(policy=POLICY, client=_client(handler)) as transport:
        adapter = GammaAdapter(transport)
        with pytest.raises(AdapterError, match="limit hors bornes"):
            adapter.markets(limit=0)
        with pytest.raises(AdapterError, match="offset négatif"):
            adapter.markets(offset=-1)


def test_clob_book_sorted_and_validated() -> None:
    payload = {
        "market": "0x" + "c" * 64,
        "asset_id": "1001",
        "timestamp": "1767225600000",
        "bids": [{"price": "0.40", "size": "20"}, {"price": "0.42", "size": "10"}],
        "asks": [{"price": "0.48", "size": "30"}, {"price": "0.46", "size": "15"}],
        "hash": "abc",
    }

    def handler(request: httpx.Request) -> httpx.Response:
        return _json(payload)

    with Transport(policy=POLICY, client=_client(handler)) as transport:
        record = ClobAdapter(transport).book("1001")
    assert record.bids == ((0.42, 10.0), (0.40, 20.0))
    assert record.asks == ((0.46, 15.0), (0.48, 30.0))
    assert record.source_ts is not None
    assert record.as_liquidity_input()["asks"] == [[0.46, 15.0], [0.48, 30.0]]


def test_clob_book_rejects_price_out_of_range() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return _json({"asset_id": "1001", "bids": [{"price": "1.5", "size": "1"}],
                      "asks": []})

    with Transport(policy=POLICY, client=_client(handler)) as transport:
        with pytest.raises(AdapterError, match="hors \\[0,1\\]"):
            ClobAdapter(transport).book("1001")


def test_clob_book_accepts_pair_encoding() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return _json({"asset_id": "1001", "bids": [["0.5", "3"]], "asks": [["0.6", "4"]]})

    with Transport(policy=POLICY, client=_client(handler)) as transport:
        record = ClobAdapter(transport).book("1001")
    assert record.bids == ((0.5, 3.0),)
    assert record.asks == ((0.6, 4.0),)


def test_clob_midpoint_and_tick() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/midpoint":
            return _json({"mid": "0.455"})
        return _json({"minimum_tick_size": "0.01"})

    with Transport(policy=POLICY, client=_client(handler)) as transport:
        adapter = ClobAdapter(transport)
        mid, _ = adapter.midpoint("1001")
        tick, _ = adapter.tick_size("1001")
    assert float(mid) == pytest.approx(0.455)
    assert float(tick) == pytest.approx(0.01)


def test_data_api_positions_are_personal_objects() -> None:
    payload = [{
        "asset": "1001", "conditionId": "0x" + "c" * 64, "size": "12.5",
        "avgPrice": "0.42", "currentValue": "5.30", "outcome": "Yes",
        "redeemable": False, "mergeable": True, "negativeRisk": False,
    }]

    def handler(request: httpx.Request) -> httpx.Response:
        return _json(payload)

    with Transport(policy=POLICY, client=_client(handler)) as transport:
        positions = DataApiAdapter(transport).positions(ADDRESS)
    assert len(positions) == 1
    assert float(positions[0].size) == pytest.approx(12.5)
    assert positions[0].mergeable is True
    assert positions[0].outcome == "Yes"


def test_data_api_rejects_bad_address() -> None:
    def handler(request: httpx.Request) -> httpx.Response:  # pragma: no cover
        return _json([])

    with Transport(policy=POLICY, client=_client(handler)) as transport:
        with pytest.raises(AdapterError, match="adresse invalide"):
            DataApiAdapter(transport).positions("not-an-address")


def test_data_api_address_never_in_path() -> None:
    seen: list[httpx.URL] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request.url)
        return _json([])

    with Transport(policy=POLICY, client=_client(handler)) as transport:
        DataApiAdapter(transport).positions(ADDRESS)
    assert seen[0].path == "/positions"
    assert ADDRESS not in seen[0].path
    assert ADDRESS in seen[0].query.decode()


def test_data_api_rejects_negative_size() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return _json([{"asset": "1", "size": "-1"}])

    with Transport(policy=POLICY, client=_client(handler)) as transport:
        with pytest.raises(AdapterError, match="taille négative"):
            DataApiAdapter(transport).positions(ADDRESS)


def test_rpc_chain_id() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return _json({"jsonrpc": "2.0", "id": 1, "result": "0x89"})

    with Transport(policy=POLICY, client=_client(handler)) as transport:
        assert PolygonRpcAdapter(transport).chain_id() == 137


def test_rpc_balance_of_calldata() -> None:
    seen: list[dict] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(json.loads(request.content))
        return _json({"jsonrpc": "2.0", "id": 1,
                      "result": "0x" + hex(12345)[2:].rjust(64, "0")})

    with Transport(policy=POLICY, client=_client(handler)) as transport:
        balance = PolygonRpcAdapter(transport).balance_of(CONTRACT, ADDRESS)
    assert balance == 12345
    call = seen[0]["params"][0]
    assert call["to"] == CONTRACT
    assert call["data"].startswith("0x70a08231")
    assert call["data"].endswith("a" * 40)


def test_rpc_balance_zero_short_hex() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return _json({"jsonrpc": "2.0", "id": 1, "result": "0x"})

    with Transport(policy=POLICY, client=_client(handler)) as transport:
        assert PolygonRpcAdapter(transport).balance_of(CONTRACT, ADDRESS) == 0


def test_rpc_rejects_bad_account() -> None:
    def handler(request: httpx.Request) -> httpx.Response:  # pragma: no cover
        return _json({"jsonrpc": "2.0", "id": 1, "result": "0x0"})

    with Transport(policy=POLICY, client=_client(handler)) as transport:
        with pytest.raises(AdapterError, match="account invalide"):
            PolygonRpcAdapter(transport).balance_of(CONTRACT, "0xshort")


def test_adapters_expose_no_write_operation() -> None:
    for adapter in (GammaAdapter, ClobAdapter, DataApiAdapter, PolygonRpcAdapter):
        public = [n for n in dir(adapter) if not n.startswith("_")]
        for name in public:
            lowered = name.lower()
            assert not any(word in lowered for word in
                           ("order", "trade", "send", "sign", "deposit", "withdraw",
                            "cancel", "approve")), f"{adapter.__name__}.{name}"
