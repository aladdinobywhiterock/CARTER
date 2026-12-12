"""Garde-fous statiques sur la frontière du noyau quantitatif."""
from __future__ import annotations

import ast
import re
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
FORMULAS = ROOT / "polyrisk" / "formulas"

FORBIDDEN_IMPORT_ROOTS = {
    "asyncio", "boto3", "http", "httpx", "importlib", "openai", "os",
    "pathlib", "psycopg", "psycopg2", "requests", "socket", "sqlalchemy",
    "subprocess", "urllib", "web3",
}
FORBIDDEN_CALL_NAMES = {
    "open", "eval", "exec", "__import__", "sign_transaction",
    "sign_message", "sign_typed_data", "send_transaction",
    "send_raw_transaction", "from_key", "from_mnemonic",
}


def _root(name: str | None) -> str:
    return (name or "").split(".", 1)[0]


def test_formulas_have_no_io_network_database_or_llm_imports() -> None:
    violations: list[str] = []
    for path in sorted(FORMULAS.rglob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    if _root(alias.name) in FORBIDDEN_IMPORT_ROOTS:
                        violations.append(f"{path.relative_to(ROOT)}:{node.lineno}: import {alias.name}")
            elif isinstance(node, ast.ImportFrom):
                if _root(node.module) in FORBIDDEN_IMPORT_ROOTS:
                    violations.append(f"{path.relative_to(ROOT)}:{node.lineno}: from {node.module}")
    assert not violations, "Imports interdits dans le noyau pur:\n" + "\n".join(violations)


def test_formulas_do_not_call_io_or_signing_primitives() -> None:
    violations: list[str] = []
    for path in sorted(FORMULAS.rglob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            func = node.func
            name = func.id if isinstance(func, ast.Name) else (func.attr if isinstance(func, ast.Attribute) else "")
            if name in FORBIDDEN_CALL_NAMES:
                violations.append(f"{path.relative_to(ROOT)}:{node.lineno}: appel {name}")
    assert not violations, "Appels interdits dans le noyau pur:\n" + "\n".join(violations)


def test_package_declares_runtime_and_test_dependencies() -> None:
    project = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]
    runtime = {re.split(r"[<=>!~ \\[]", dep, maxsplit=1)[0].lower() for dep in project["dependencies"]}
    test = {re.split(r"[<=>!~ \\[]", dep, maxsplit=1)[0].lower() for dep in project["optional-dependencies"]["test"]}
    assert {"numpy", "scipy"} <= runtime
    assert {"pytest", "hypothesis"} <= test
