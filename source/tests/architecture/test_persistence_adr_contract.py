"""Contrat d'architecture de la persistance des rapports (ADR-0001, migration 0065).

Vérifie que :
- le paquet ``api`` n'importe jamais de pilote SQL ;
- l'adaptateur ``adapters.report_store`` ne porte aucune capacité d'ordre ni de
  signature et n'écrit que dans ``risk_report``, sa provenance et ses entrées ;
- la migration 0065 sépare résolveur d'identité et rôle de stockage, résout
  l'identité par le registre 0064, et isole par locataire ET sujet ;
- la migration et l'adaptateur sont livrés dans le paquet.
"""
from __future__ import annotations

import ast
import re
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
MIGRATION_0065 = (
    ROOT / "schema" / "migrations" / "0065_api_report_store.sql"
).read_text(encoding="utf-8")
ADAPTER = ROOT / "adapters" / "report_store.py"
APP = ROOT / "api" / "app.py"


def _norm(sql: str) -> str:
    return re.sub(r"\s+", " ", sql.lower())


def _imports(path: Path) -> set[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    names: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            names.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            names.add(node.module or "")
    return {name.split(".", 1)[0] for name in names if name}


def test_api_never_imports_a_sql_driver():
    for path in sorted((ROOT / "api").rglob("*.py")):
        roots = _imports(path)
        assert not (roots & {"psycopg", "psycopg2", "psycopg_pool", "sqlalchemy"}), (
            f"{path.name} importe un pilote SQL"
        )


def test_adapter_has_no_trading_signing_or_network_dependency():
    forbidden = {
        "web3", "eth_account", "eth_keys", "eth_abi", "boto3", "botocore",
        "requests", "httpx", "socket", "urllib",
    }
    assert not (_imports(ADAPTER) & forbidden), "import interdit dans l'adaptateur"


def test_adapter_writes_only_report_tables():
    source = ADAPTER.read_text(encoding="utf-8")
    write_targets = set(re.findall(r"INSERT INTO (private\.[a-z_]+|market\.[a-z_]+)", source))
    assert write_targets == {
        "private.risk_report",
        "private.risk_report_provenance",
        "private.report_input",
    }, write_targets
    # Les rapports ne sont jamais modifiés ni supprimés par l'adaptateur.
    for verb in ("UPDATE private.risk_report", "DELETE FROM private.risk_report",
                 "TRUNCATE", "DELETE FROM private.report_input"):
        assert verb not in source, verb
    # L'adaptateur ne touche jamais au registre ni aux tables de marché autres
    # que compute_env.
    for table in ("private.tenant", "private.tenant_subject", "private.subject"):
        assert f"INSERT INTO {table}" not in source
        assert f"UPDATE {table}" not in source
        assert f"DELETE FROM {table}" not in source


def test_adapter_never_converts_jwt_strings_to_uuids():
    source = ADAPTER.read_text(encoding="utf-8")
    assert "resolve_api_identity" in source
    # uuid.UUID est réservé à la validation du path report_id, jamais à la
    # conversion d'un claim JWT ou d'un hash.
    for pattern in ("uuid5(", "uuid3("):
        assert pattern not in source, pattern
    assert "uuid.UUID(report_id)" in source
    # Les UUIDs d'identité viennent exclusivement de la résolution en base.
    assert "str(row[\"tenant_id\"])" in source and "str(row[\"subject_id\"])" in source


def test_migration_preserves_engine_children_access_for_subjectless_reports():
    norm = _norm(MIGRATION_0065)
    assert norm.count("r.subject_id is not distinct from private.current_subject()") == 2
    assert "create policy engine_write on private.risk_report_provenance" in norm
    assert "create policy engine_write on private.report_input" in norm


def test_migration_separates_identity_resolver_from_report_store():
    norm = _norm(MIGRATION_0065)
    assert "create role polyrisk_identity_resolver nologin" in norm
    assert "create role polyrisk_report_store nologin" in norm
    assert "create or replace function private.resolve_api_identity(" in norm
    assert "security definer" in norm
    assert "set search_path = pg_catalog, private" in norm
    # Le résolveur lit le registre ; le rôle de stockage non.
    assert "revoke all on private.tenant, private.tenant_subject, private.subject from polyrisk_report_store" in norm
    assert "revoke all on private.risk_report, private.risk_report_provenance, private.report_input from polyrisk_identity_resolver" in norm


def test_migration_is_tenant_and_subject_scoped():
    norm = _norm(MIGRATION_0065)
    assert "and tenant_id = private.current_tenant()" in norm
    assert "subject_id = private.current_subject()" in norm
    assert "create policy report_store_read on private.risk_report" in norm
    assert "create policy report_store_write on private.risk_report" in norm
    assert "for select to polyrisk_report_store" in norm
    assert "for insert to polyrisk_report_store" in norm
    # Le rôle de stockage n'a ni UPDATE, ni DELETE, ni lecture du registre.
    assert not re.search(
        r"grant[^;]*(update|delete|truncate)[^;]*to polyrisk_report_store", norm
    )
    assert "grant select on private.tenant" not in norm


def test_migration_keeps_deduplication_and_environment_link():
    norm = _norm(MIGRATION_0065)
    assert "create unique index if not exists risk_report_dedup" in norm
    assert "tenant_id, subject_id, as_of, formula_version, input_hash" in norm
    assert "nulls not distinct" in norm
    assert "drop index private.risk_report_dedup" in norm
    assert "grant select on market.compute_env to polyrisk_report_store" in norm


def test_production_refuses_silent_in_memory_fallback():
    source = APP.read_text(encoding="utf-8")
    assert "POLYRISK_REPORT_STORE_DSN" in source
    assert "POLYRISK_ENV" in source and "production" in source
    assert "aucun repli sur le magasin en mémoire" in source


def test_persistence_extra_and_artifacts_are_packaged():
    project = tomllib.loads(
        (ROOT / "pyproject.toml").read_text(encoding="utf-8")
    )["project"]
    deps = project["optional-dependencies"]["persistence"]
    names = {dep.split("[", 1)[0].split(">", 1)[0].split("=", 1)[0] for dep in deps}
    assert {"psycopg", "psycopg-pool"} <= names
    manifest = (ROOT / "pyproject.toml").read_text(encoding="utf-8")
    assert "0065_api_report_store.sql" in manifest
    assert "adapters*" in manifest
