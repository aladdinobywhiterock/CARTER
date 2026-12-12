from pathlib import Path
import re

ROOT = Path(__file__).resolve().parents[2]
ROLE_SQL = (ROOT / "schema" / "roles_v0.6.sql").read_text()
MIGRATION_SQL = (ROOT / "schema" / "migrations" / "0062_crowd_access_and_assignment_integrity.sql").read_text()

def _normalise(sql: str) -> str:
    return re.sub(r"\s+", " ", sql.lower())

def test_forecast_api_is_explicitly_revoked_from_sensitive_tables():
    for sql in (ROLE_SQL, MIGRATION_SQL):
        norm = _normalise(sql)
        assert "revoke all on private.forecast_batch, private.forecast_assignment, private.batch_anchor" in norm
        assert "from public, polyrisk_forecast_api" in norm
        assert "grant select on private.forecast_batch, private.forecast_assignment to polyrisk_forecast_api" in norm
        assert "revoke insert on private.forecast from polyrisk_forecast_api" in norm
        assert "create or replace function private.submit_forecast(" in norm
        assert "grant execute on function private.submit_forecast(uuid,uuid,bigint,numeric,numeric,bigint,bytea,bytea,text,bigint) to polyrisk_forecast_api" in norm
        assert "revoke all on private.forecast from public, polyrisk_forecast_api" in norm

def test_forecast_api_has_only_subject_scoped_assignment_read_and_no_anchor_access():
    for sql in (ROLE_SQL, MIGRATION_SQL):
        norm = _normalise(sql)
        assert "grant select on private.forecast_batch, private.forecast_assignment to polyrisk_forecast_api" in norm
        assert not re.search(r"grant\s+select\s*,\s*insert\s+on\s+private\.forecast_assignment\s+to\s+polyrisk_forecast_api", norm)
        assert not re.search(r"grant\s+select(?:\s*,\s*insert)?\s+on\s+private\.batch_anchor\s+to\s+polyrisk_forecast_api", norm)
        assert "create policy forecast_api_reads_own_assignments on private.forecast_assignment" in norm

def test_scorer_reads_forecasts_only_through_reveal_rls():
    norm = _normalise(ROLE_SQL)
    assert "create policy scorer_reads_revealed_forecasts on private.forecast" in norm
    assert "using (private.forecast_batch_is_revealed(batch_id))" in norm
    assert "create policy scorer_reads_revealed_assignments on private.forecast_assignment" in norm

def test_assignment_response_and_nonresponse_are_mutually_exclusive():
    for name in ("schema_v0.5.sql", "schema_v0.6.sql"):
        sql = _normalise((ROOT / "schema" / name).read_text())
        assert "check (not responded or nonresponse_code is null)" in sql
        assert "nonresponse_code = null" in sql


def test_forecast_api_assignments_are_subject_scoped_and_not_globally_readable():
    norm = _normalise(ROLE_SQL)
    assert "create policy forecast_api_reads_own_assignments on private.forecast_assignment" in norm
    assert "using (private.forecaster_is_current_subject(forecaster_id))" in norm
    for sql in (ROLE_SQL, MIGRATION_SQL):
        norm = _normalise(sql)
        assert "if not private.forecaster_is_current_subject(p_forecaster_id) then" in norm
        assert "drop policy if exists forecast_api_insert_open on private.forecast" in norm
        assert "create policy forecast_api_insert_open on private.forecast" not in norm
    for sql in (ROLE_SQL, MIGRATION_SQL):
        norm = _normalise(sql)
        assert "revoke all on private.forecaster from polyrisk_forecast_api" in norm
        assert "revoke all on private.subject from public, polyrisk_forecast_api, polyrisk_batch_operator, polyrisk_scorer" in norm
        assert "revoke select (id, hmac_key_id, cipher_key_id, legal_basis, consent_at, retention_until, erased_at, key_destroyed_at, erasure_reference, created_at)" in norm


def test_future_market_and_private_objects_revoke_public_defaults():
    for sql in (ROLE_SQL, MIGRATION_SQL):
        norm = _normalise(sql)
        assert "alter default privileges revoke all on tables from public" in norm
        assert "alter default privileges revoke all on sequences from public" in norm
        assert "alter default privileges revoke execute on functions from public" in norm
        assert "alter default privileges in schema market revoke execute on functions from public" in norm
        assert "alter default privileges in schema private revoke execute on functions from public" in norm


def test_public_cannot_execute_market_or_private_functions():
    for sql in (ROLE_SQL, MIGRATION_SQL):
        norm = _normalise(sql)
        assert "revoke execute on all functions in schema market, private from public" in norm
        assert "alter default privileges revoke execute on functions from public" in norm


def test_security_definer_search_paths_do_not_include_public_schema():
    for sql in (ROLE_SQL, MIGRATION_SQL):
        norm = _normalise(sql)
        assert "search_path = pg_catalog, private, market, public" not in norm
        assert "search_path = pg_catalog, private, market" in norm


def test_scorer_forecaster_grant_is_column_minimal():
    for sql in (ROLE_SQL, MIGRATION_SQL):
        norm = _normalise(sql)
        assert "revoke all on private.forecaster from public, polyrisk_forecast_api, polyrisk_batch_operator, polyrisk_scorer" in norm
        assert "grant select (id, created_at, verified_at) on private.forecaster to polyrisk_scorer" in norm
        assert "grant select on private.forecaster to polyrisk_scorer" not in norm
        assert "revoke select (id, subject_id, handle_hmac, handle_hmac_key_id, handle_cipher, cipher_key_id, created_at, verified_at)" in norm


def test_legacy_crowd_role_grants_are_revoked_before_narrow_regrant():
    for sql in (ROLE_SQL, MIGRATION_SQL):
        norm = _normalise(sql)
        assert "from public, polyrisk_forecast_api, polyrisk_batch_operator, polyrisk_scorer" in norm
        assert "revoke all on private.forecast from public, polyrisk_forecast_api, polyrisk_batch_operator, polyrisk_scorer" in norm
        assert "grant insert (batch_id, forecaster_id, market_id, nonresponse_code) on private.forecast_assignment to polyrisk_batch_operator" in norm
        assert "grant update (nonresponse_code) on private.forecast_assignment to polyrisk_batch_operator" in norm
        assert "grant insert (id, closes_at) on private.forecast_batch to polyrisk_batch_operator" in norm
        assert "grant select, insert on private.forecast_score, private.forecaster_score_history to polyrisk_scorer" in norm


def test_assignment_insert_trigger_cannot_forge_a_response():
    schema = _normalise((ROOT / "schema" / "schema_v0.6.sql").read_text())
    trigger = schema.split("create or replace function private.guard_forecast_assignment_insert()", 1)[1].split("create table private.batch_anchor", 1)[0]
    assert "new.responded := false" in trigger
    assert "new.responded_at := null" in trigger


def test_scorer_has_no_subject_or_encrypted_forecast_metadata_grants():
    role_norm = _normalise(ROLE_SQL)
    migration_norm = _normalise(MIGRATION_SQL)
    assert "on private.subject to polyrisk_engine, polyrisk_private_ingest" in role_norm
    assert "on private.subject to polyrisk_engine, polyrisk_private_ingest, polyrisk_scorer" not in role_norm
    for norm in (role_norm, migration_norm):
        assert "revoke all on private.subject from public, polyrisk_forecast_api, polyrisk_batch_operator, polyrisk_scorer" in norm
        assert "revoke select (id, hmac_key_id, cipher_key_id, legal_basis, consent_at, retention_until, erased_at, key_destroyed_at, erasure_reference, created_at)" in norm
        assert "grant select (id, created_at, verified_at) on private.forecaster to polyrisk_scorer" in norm


def test_0063_revokes_all_column_privileges_and_regrants_minimum():
    sql = (ROOT / "schema" / "migrations" / "0063_crowd_column_privilege_minimisation.sql").read_text()
    norm = _normalise(sql)
    assert "revoke all (id, hmac_key_id, cipher_key_id, legal_basis, consent_at, retention_until" in norm
    assert "revoke all (id, subject_id, handle_hmac, handle_hmac_key_id, handle_cipher" in norm
    assert "revoke all (id, batch_id, forecaster_id, market_id, p, p_market, p_market_snapshot_id" in norm
    assert "grant select (id, batch_id, forecaster_id, market_id, p, p_market, p_market_snapshot_id" in norm
    assert "thesis_cipher, falsifiers_cipher, payload_key_id" in norm
    assert "s.retention_until > statement_timestamp()" in norm
    assert "s.key_destroyed_at is null" in norm


def test_0063_restricts_function_execution_to_operational_roles():
    norm = _normalise((ROOT / "schema" / "migrations" / "0063_crowd_column_privilege_minimisation.sql").read_text())
    assert "revoke all on function private.submit_forecast" in norm
    assert "to polyrisk_forecast_api" in norm
    assert "revoke all on function private.forecast_batch_is_revealed(uuid)" in norm
    assert "to polyrisk_scorer" in norm


def test_0063_column_privilege_reset_covers_every_sensitive_crowd_table():
    norm = _normalise((ROOT / "schema" / "migrations" / "0063_crowd_column_privilege_minimisation.sql").read_text())
    for table in (
        "subject", "forecaster", "forecast_batch", "forecast_assignment", "batch_anchor",
        "forecast", "forecast_score", "forecaster_score_history",
    ):
        assert re.search(rf"revoke all\s*\([^;]+\)\s*on table private\.{table}\s+from", norm), table
