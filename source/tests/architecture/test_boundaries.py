"""Garde-fous statiques sur la frontière read-only de l'application.

Ces tests ne remplacent pas le contrôle à l'exécution (politique d'egress,
proxy filtrant) : ils empêchent seulement qu'un chemin d'écriture apparaisse
par accident dans le code applicatif.
"""
from __future__ import annotations

import ast
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
REPO = ROOT.parent
APPLICATION_PACKAGES = ("api", "ingestion")

FORBIDDEN_IMPORT_ROOTS = {
    "web3", "eth_account", "eth_keys", "boto3", "botocore",
    "psycopg", "psycopg2", "sqlalchemy", "requests",
}
FORBIDDEN_CALL_NAMES = {
    "sign_transaction", "sign_message", "sign_typed_data", "send_transaction",
    "send_raw_transaction", "sendTransaction", "sendRawTransaction",
    "create_order", "post_order", "cancel_order", "place_order",
    "deposit", "withdraw", "approve", "transfer",
}
FORBIDDEN_ROUTE_WORDS = ("order", "trade", "deposit", "withdraw", "transfer", "sign", "approve")


def _python_files(package: str) -> list[Path]:
    return sorted((ROOT / package).rglob("*.py"))


def test_application_code_has_no_trading_or_signing_dependency() -> None:
    violations: list[str] = []
    for package in APPLICATION_PACKAGES:
        for path in _python_files(package):
            tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
            for node in ast.walk(tree):
                if isinstance(node, ast.Import):
                    for alias in node.names:
                        if alias.name.split(".", 1)[0] in FORBIDDEN_IMPORT_ROOTS:
                            violations.append(
                                f"{path.relative_to(ROOT)}:{node.lineno}: import {alias.name}")
                elif isinstance(node, ast.ImportFrom):
                    module = node.module or ""
                    if module.split(".", 1)[0] in FORBIDDEN_IMPORT_ROOTS:
                        violations.append(
                            f"{path.relative_to(ROOT)}:{node.lineno}: from {module}")
    assert not violations, "Dépendances d'écriture dans le code applicatif:\n" + "\n".join(violations)


def test_application_code_does_not_call_write_primitives() -> None:
    violations: list[str] = []
    for package in APPLICATION_PACKAGES:
        for path in _python_files(package):
            tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
            for node in ast.walk(tree):
                if not isinstance(node, ast.Call):
                    continue
                func = node.func
                name = (func.id if isinstance(func, ast.Name)
                        else func.attr if isinstance(func, ast.Attribute) else "")
                if name in FORBIDDEN_CALL_NAMES:
                    violations.append(f"{path.relative_to(ROOT)}:{node.lineno}: appel {name}")
    assert not violations, "Appels d'écriture dans le code applicatif:\n" + "\n".join(violations)


def test_api_routes_are_read_only() -> None:
    from api.app import create_app

    app = create_app(secret="x" * 32)
    for route in app.routes:
        path = getattr(route, "path", "")
        methods = getattr(route, "methods", set()) or set()
        if not path.startswith("/v1"):
            continue
        assert methods <= {"GET", "POST"}, f"{path} expose {sorted(methods)}"
        for word in FORBIDDEN_ROUTE_WORDS:
            assert word not in path.lower(), f"route {path} contient {word!r}"


def test_egress_policy_file_is_present_and_restrictive() -> None:
    from ingestion.egress import FORBIDDEN_JSONRPC, EgressDenied, load_policy

    policy = load_policy(REPO / "ci" / "egress_policy.yaml")
    assert policy.rules, "politique d'egress vide"
    assert policy.deny_hosts, "aucun hôte explicitement bloqué"
    # Rien de ce qui écrit sur une chaîne ne doit être joignable.
    for rule in policy.rules:
        assert not (rule.jsonrpc_methods & FORBIDDEN_JSONRPC), rule.host
        assert not any(path.lower().startswith(("/order", "/auth")) for path in rule.paths), rule.host
    for host in ("polygon-rpc.com", "clob.polymarket.com"):
        rule = next(r for r in policy.rules if r.host == host)
        assert "eth_sendRawTransaction" not in rule.jsonrpc_methods
    with pytest.raises(EgressDenied):
        policy.check("polygon-rpc.com", "POST", "/",
                     jsonrpc_method="eth_sendRawTransaction")


def test_ingestion_is_not_reachable_from_the_pure_core() -> None:
    """Le noyau ne doit jamais importer la couche d'ingestion (règle d'or §10)."""
    violations: list[str] = []
    for path in sorted((ROOT / "polyrisk").rglob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom) and (node.module or "").split(".", 1)[0] in {
                "ingestion", "api"}:
                violations.append(f"{path.relative_to(ROOT)}:{node.lineno}")
            elif isinstance(node, ast.Import):
                for alias in node.names:
                    if alias.name.split(".", 1)[0] in {"ingestion", "api"}:
                        violations.append(f"{path.relative_to(ROOT)}:{node.lineno}")
    assert not violations, "Le noyau importe une couche applicative:\n" + "\n".join(violations)
