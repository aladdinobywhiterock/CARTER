"""Tests de la politique d'egress : deny-by-default, écritures refusées."""
from __future__ import annotations

from pathlib import Path

import pytest

from ingestion.egress import (
    FORBIDDEN_JSONRPC,
    EgressDenied,
    EgressPolicy,
    Rule,
    load_policy,
    parse_policy,
)

REPO_ROOT = Path(__file__).resolve().parents[2]
POLICY_PATH = REPO_ROOT.parent / "ci" / "egress_policy.yaml"


@pytest.fixture(scope="module")
def policy() -> EgressPolicy:
    return load_policy(POLICY_PATH)


def test_policy_file_exists_and_parses(policy: EgressPolicy) -> None:
    assert len(policy.rules) == 4, [r.host for r in policy.rules]
    hosts = {r.host for r in policy.rules}
    assert hosts == {
        "gamma-api.polymarket.com",
        "clob.polymarket.com",
        "data-api.polymarket.com",
        "polygon-rpc.com",
    }


def test_empty_policy_denies_everything() -> None:
    with pytest.raises(EgressDenied):
        EgressPolicy().check("gamma-api.polymarket.com", "GET", "/markets")


def test_allowed_read_requests(policy: EgressPolicy) -> None:
    assert policy.allowed("gamma-api.polymarket.com", "GET", "/markets")
    assert policy.allowed("gamma-api.polymarket.com", "GET", "/markets/123")
    assert policy.allowed("clob.polymarket.com", "GET", "/book")
    assert policy.allowed("clob.polymarket.com", "GET", "/time")
    assert policy.allowed("data-api.polymarket.com", "GET", "/positions")


def test_unknown_host_denied(policy: EgressPolicy) -> None:
    with pytest.raises(EgressDenied, match="aucune règle"):
        policy.check("evil.example.com", "GET", "/markets")


def test_unknown_path_and_method_denied(policy: EgressPolicy) -> None:
    with pytest.raises(EgressDenied):
        policy.check("gamma-api.polymarket.com", "GET", "/orders")
    with pytest.raises(EgressDenied):
        policy.check("clob.polymarket.com", "POST", "/book")


@pytest.mark.parametrize("method", ["PUT", "PATCH", "DELETE", "TRACE", "CONNECT"])
def test_write_and_exotic_methods_denied(policy: EgressPolicy, method: str) -> None:
    with pytest.raises(EgressDenied):
        policy.check("clob.polymarket.com", method, "/book")


@pytest.mark.parametrize("method", sorted(FORBIDDEN_JSONRPC))
def test_forbidden_jsonrpc_methods_denied(policy: EgressPolicy, method: str) -> None:
    with pytest.raises(EgressDenied, match="écriture interdite"):
        policy.check("polygon-rpc.com", "POST", "/", jsonrpc_method=method)


def test_allowed_jsonrpc_methods(policy: EgressPolicy) -> None:
    for method in ("eth_call", "eth_getLogs", "eth_chainId", "eth_getBlockByNumber"):
        assert policy.allowed("polygon-rpc.com", "POST", "/", jsonrpc_method=method), method


def test_jsonrpc_method_not_listed_denied(policy: EgressPolicy) -> None:
    with pytest.raises(EgressDenied, match="aucune règle"):
        policy.check("polygon-rpc.com", "POST", "/", jsonrpc_method="debug_traceCall")


def test_invalid_jsonrpc_name_denied(policy: EgressPolicy) -> None:
    with pytest.raises(EgressDenied):
        policy.check("polygon-rpc.com", "POST", "/", jsonrpc_method="eth_call; drop")


def test_kalshi_denied_by_deny_list() -> None:
    policy = EgressPolicy(
        rules=(Rule(host="*.kalshi.com", methods=frozenset({"GET"}), paths=("*",)),),
        deny_hosts=("*.kalshi.com",),
    )
    with pytest.raises(EgressDenied, match="explicitement bloqué"):
        policy.check("api.kalshi.com", "GET", "/markets")


def test_invalid_host_rejected(policy: EgressPolicy) -> None:
    for host in ("", "https://gamma-api.polymarket.com", "gamma-api.polymarket.com:443"):
        with pytest.raises(EgressDenied, match="hôte invalide"):
            policy.check(host, "GET", "/markets")


def test_host_match_is_case_insensitive(policy: EgressPolicy) -> None:
    assert policy.allowed("GAMMA-API.POLYMARKET.COM", "GET", "/markets")


def test_parse_policy_rejects_empty_document() -> None:
    assert parse_policy("version: 1\n").rules == ()
