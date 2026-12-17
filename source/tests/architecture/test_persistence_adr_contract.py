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
MIGRATION_0066 = (
    ROOT / "schema" / "migrations" / "0066_api_db_identity.sql"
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
    assert "0066_api_db_identity.sql" in manifest
    assert "adapters*" in manifest


# -- SEC-02 (migration 0066) : identité RLS dérivée de session_user -------------

def test_0066_binds_rls_context_to_session_user_not_guc():
    norm = _norm(MIGRATION_0066)
    assert "create table if not exists private.api_db_principal" in norm
    assert "role_name name primary key" in norm
    assert "alter table private.api_db_principal enable row level security" in norm
    assert "revoke all on private.api_db_principal from public" in norm
    assert ("revoke all on private.api_db_principal "
            "from polyrisk_report_store, polyrisk_identity_resolver") in norm
    assert "where p.role_name = session_user::name" in norm
    assert "create or replace function private.resolve_api_identity_for_session(" in norm
    assert "and p.role_name = session_user::name" in norm
    # Les policies du rôle de stockage lisent le contexte lié à session_user.
    assert norm.count("subject_id = private.current_db_subject()") == 5
    assert norm.count("tenant_id = private.current_db_tenant()") == 5
    for policy in ("report_store_read on private.risk_report",
                   "report_store_write on private.risk_report",
                   "report_store_read on private.risk_report_provenance",
                   "report_store_write on private.risk_report_provenance",
                   "report_store_write on private.report_input"):
        assert f"create policy {policy}" in norm
    # Aucune policy report_store_* de 0066 ne dépend des GUC.
    for block in re.findall(r"create policy report_store_[^;]+;", norm):
        assert "current_setting" not in block, block
        assert "current_subject()" not in block and "current_tenant()" not in block
    # L'ancien résolveur non lié à session_user est retiré au rôle applicatif.
    assert ("revoke execute on function private.resolve_api_identity(text, text, text) "
            "from polyrisk_identity_resolver") in norm
    # Le nouveau résolveur n'est accordé qu'au résolveur d'identité.
    assert ("grant execute on function private.resolve_api_identity_for_session(text, text, text) "
            "to polyrisk_identity_resolver") in norm
    assert norm.count("grant execute on function private.resolve_api_identity_for_session") == 1


def test_0066_is_packaged_and_adapter_writes_no_identity_guc():
    source = ADAPTER.read_text(encoding="utf-8")
    assert "resolve_api_identity_for_session" in source
    assert "set_config" not in source
    assert "current_setting" not in source
    # Le contexte de session n'est plus positionné par l'adaptateur (hors commentaires).
    code_lines = [line.split("#", 1)[0] for line in source.splitlines()]
    code = "\n".join(code_lines)
    assert "polyrisk.tenant_id" not in code and "polyrisk.subject_id" not in code
    assert "private.current_db_tenant" not in code


# -- DB-05 (migration 0067) : stockage WORM et chaîne de preuve ------------------

MIGRATION_0067 = (
    ROOT / "schema" / "migrations" / "0067_worm_object_lock.sql"
).read_text(encoding="utf-8")
WORM_ADAPTER = ROOT / "adapters" / "worm_store.py"


def test_0067_worm_entry_is_immutable_and_rls_scoped_to_session_user():
    norm = _norm(MIGRATION_0067)
    assert "create table if not exists private.worm_entry" in norm
    assert "object_lock_mode = 'compliance'" in norm
    assert "alter table private.worm_entry enable row level security" in norm
    assert "create policy report_store_read on private.worm_entry" in norm
    assert "create policy report_store_write on private.worm_entry" in norm
    assert "subject_id = private.current_db_subject()" in norm
    assert "tenant_id = private.current_db_tenant()" in norm
    # Aucune policy WORM ne lit les GUC applicatifs.
    for block in re.findall(r"create policy report_store_[^;]+;", norm):
        assert "current_setting" not in block
        assert "current_subject()" not in block and "current_tenant()" not in block
    # Immuabilité : trigger de chaîne et trigger de garde UPDATE/DELETE.
    assert "create trigger worm_entry_chain_guard" in norm
    assert "create trigger worm_entry_immutable" in norm
    assert "before update or delete on private.worm_entry" in norm
    assert "update interdit" in norm and "échéance de rétention" in norm
    assert "create or replace function private.verify_worm_chain(" in norm
    assert "revoke all on private.worm_entry from public" in norm
    assert not re.search(r"grant[^;]*(update|delete|truncate)[^;]*polyrisk_report_store", norm)


def test_0067_is_packaged_and_worm_adapter_imports_no_cloud_sdk():
    manifest = (ROOT / "pyproject.toml").read_text(encoding="utf-8")
    assert "0067_worm_object_lock.sql" in manifest
    imports = _imports(WORM_ADAPTER)
    assert not (imports & {"boto3", "botocore", "requests", "httpx", "socket", "urllib"})
    source = WORM_ADAPTER.read_text(encoding="utf-8")
    assert "current_db_tenant" not in source and "set_config" not in source
    # L'adaptateur n'écrit que des preuves, jamais dans les rapports ni les GUC.
    write_targets = set(re.findall(r"INSERT INTO (private\.[a-z_]+)", source))
    assert write_targets == {"private.worm_entry"}, write_targets
