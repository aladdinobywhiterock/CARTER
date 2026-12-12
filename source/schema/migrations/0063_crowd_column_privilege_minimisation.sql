-- POLYRISK v0.6.5 migration 0063
-- Tighten column-level grants left by an earlier 0062 deployment.
-- Execute as the schema owner (or SET ROLE to it) after migration 0062.
-- Safe to replay: all grants are reset before the target matrix is re-applied.
BEGIN;

DO $$
BEGIN
    IF to_regclass('private.forecast') IS NULL
       OR to_regclass('private.forecast_assignment') IS NULL
       OR to_regclass('private.forecast_batch') IS NULL
       OR to_regclass('private.batch_anchor') IS NULL
       OR to_regclass('private.forecaster') IS NULL
       OR to_regclass('private.subject') IS NULL THEN
        RAISE EXCEPTION 'migration 0063 exige le schéma Crowd v0.6 et la migration 0062';
    END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname='polyrisk_forecast_api')
       OR NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname='polyrisk_batch_operator')
       OR NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname='polyrisk_scorer') THEN
        RAISE EXCEPTION 'migration 0063 : rôles Crowd manquants ; appliquer le script roles v0.6';
    END IF;
END $$;

GRANT USAGE ON SCHEMA private TO polyrisk_forecast_api, polyrisk_batch_operator, polyrisk_scorer;

-- Sujet et forecaster : aucun service Crowd ne lit l'identité, les handles ou les clés.
REVOKE ALL ON private.subject
    FROM PUBLIC, polyrisk_forecast_api, polyrisk_batch_operator, polyrisk_scorer;
REVOKE ALL (id, hmac_key_id, cipher_key_id, legal_basis, consent_at, retention_until,
            erased_at, key_destroyed_at, erasure_reference, created_at)
    ON TABLE private.subject FROM PUBLIC, polyrisk_forecast_api, polyrisk_batch_operator, polyrisk_scorer;

REVOKE ALL ON private.forecaster
    FROM PUBLIC, polyrisk_forecast_api, polyrisk_batch_operator, polyrisk_scorer;
REVOKE ALL (id, subject_id, handle_hmac, handle_hmac_key_id, handle_cipher,
            cipher_key_id, created_at, verified_at)
    ON TABLE private.forecaster FROM PUBLIC, polyrisk_forecast_api, polyrisk_batch_operator, polyrisk_scorer;
GRANT SELECT (id, created_at, verified_at) ON private.forecaster TO polyrisk_scorer;

-- Reset both table-level and column-level rights on all Crowd workflow tables.
REVOKE ALL ON private.forecast_batch, private.forecast_assignment, private.batch_anchor
    FROM PUBLIC, polyrisk_forecast_api, polyrisk_batch_operator, polyrisk_scorer;
REVOKE INSERT (id, closes_at, created_at, closed_at, revealed_at, state),
       UPDATE (id, closes_at, created_at, closed_at, revealed_at, state)
    ON private.forecast_batch FROM PUBLIC, polyrisk_forecast_api, polyrisk_batch_operator, polyrisk_scorer;
REVOKE INSERT (batch_id, forecaster_id, market_id, assigned_at, responded, responded_at, nonresponse_code),
       UPDATE (batch_id, forecaster_id, market_id, assigned_at, responded, responded_at, nonresponse_code)
    ON private.forecast_assignment FROM PUBLIC, polyrisk_forecast_api, polyrisk_batch_operator, polyrisk_scorer;
REVOKE INSERT (batch_id, merkle_root, hash_algorithm, leaf_count, tree_version, provider, anchor_ref, anchored_at),
       UPDATE (batch_id, merkle_root, hash_algorithm, leaf_count, tree_version, provider, anchor_ref, anchored_at)
    ON private.batch_anchor FROM PUBLIC, polyrisk_forecast_api, polyrisk_batch_operator, polyrisk_scorer;
REVOKE ALL (id, closes_at, closed_at, revealed_at, state, created_at)
    ON TABLE private.forecast_batch FROM PUBLIC, polyrisk_forecast_api, polyrisk_batch_operator, polyrisk_scorer;
REVOKE ALL (batch_id, forecaster_id, market_id, assigned_at, responded, responded_at, nonresponse_code)
    ON TABLE private.forecast_assignment FROM PUBLIC, polyrisk_forecast_api, polyrisk_batch_operator, polyrisk_scorer;
REVOKE ALL (batch_id, merkle_root, hash_algorithm, leaf_count, tree_version, provider, anchor_ref, anchored_at)
    ON TABLE private.batch_anchor FROM PUBLIC, polyrisk_forecast_api, polyrisk_batch_operator, polyrisk_scorer;

-- Forecast: API/operator get no direct access; scorer gets only fields needed for scoring.
REVOKE ALL ON private.forecast
    FROM PUBLIC, polyrisk_forecast_api, polyrisk_batch_operator, polyrisk_scorer;
REVOKE SELECT (id, batch_id, forecaster_id, market_id, p, p_market, p_market_snapshot_id,
               thesis_cipher, falsifiers_cipher, payload_key_id, submitted_at, receipt_hash, supersedes),
       INSERT (id, batch_id, forecaster_id, market_id, p, p_market, p_market_snapshot_id,
               thesis_cipher, falsifiers_cipher, payload_key_id, submitted_at, receipt_hash, supersedes),
       UPDATE (id, batch_id, forecaster_id, market_id, p, p_market, p_market_snapshot_id,
               thesis_cipher, falsifiers_cipher, payload_key_id, submitted_at, receipt_hash, supersedes)
    ON private.forecast FROM PUBLIC, polyrisk_forecast_api, polyrisk_batch_operator, polyrisk_scorer;
REVOKE ALL (id, batch_id, forecaster_id, market_id, p, p_market, p_market_snapshot_id,
            thesis_cipher, falsifiers_cipher, payload_key_id, submitted_at, receipt_hash, supersedes)
    ON TABLE private.forecast FROM PUBLIC, polyrisk_forecast_api, polyrisk_batch_operator, polyrisk_scorer;
GRANT SELECT (id, batch_id, forecaster_id, market_id, p, p_market, p_market_snapshot_id,
              submitted_at, receipt_hash, supersedes)
    ON private.forecast TO polyrisk_scorer;

-- Append-only score tables: revoke all old grants before restoring scorer's SELECT/INSERT.
REVOKE ALL ON private.forecast_score, private.forecaster_score_history
    FROM PUBLIC, polyrisk_forecast_api, polyrisk_batch_operator, polyrisk_scorer;
REVOKE SELECT (id, forecast_id, settlement_event_id, block_id, outcome_value, scoring_eligible,
               exclusion_reason, brier, log_loss, market_brier, scoring_version, scored_at),
       INSERT (id, forecast_id, settlement_event_id, block_id, outcome_value, scoring_eligible,
               exclusion_reason, brier, log_loss, market_brier, scoring_version, scored_at),
       UPDATE (id, forecast_id, settlement_event_id, block_id, outcome_value, scoring_eligible,
               exclusion_reason, brier, log_loss, market_brier, scoring_version, scored_at)
    ON private.forecast_score FROM PUBLIC, polyrisk_forecast_api, polyrisk_batch_operator, polyrisk_scorer;
REVOKE SELECT (forecaster_id, as_of, n_resolved, n_blocks, brier, log_loss, bss,
               bss_ci_low, bss_ci_high, scoring_version),
       INSERT (forecaster_id, as_of, n_resolved, n_blocks, brier, log_loss, bss,
               bss_ci_low, bss_ci_high, scoring_version),
       UPDATE (forecaster_id, as_of, n_resolved, n_blocks, brier, log_loss, bss,
               bss_ci_low, bss_ci_high, scoring_version)
    ON private.forecaster_score_history FROM PUBLIC, polyrisk_forecast_api, polyrisk_batch_operator, polyrisk_scorer;
REVOKE ALL (id, forecast_id, settlement_event_id, block_id, outcome_value, scoring_eligible,
            exclusion_reason, brier, log_loss, market_brier, scoring_version, scored_at)
    ON TABLE private.forecast_score FROM PUBLIC, polyrisk_forecast_api, polyrisk_batch_operator, polyrisk_scorer;
REVOKE ALL (forecaster_id, as_of, n_resolved, n_blocks, brier, log_loss, bss,
            bss_ci_low, bss_ci_high, scoring_version)
    ON TABLE private.forecaster_score_history FROM PUBLIC, polyrisk_forecast_api, polyrisk_batch_operator, polyrisk_scorer;

-- Regrant the strict operational matrix.
GRANT SELECT ON private.forecast_batch, private.forecast_assignment TO polyrisk_forecast_api;
GRANT SELECT ON private.forecast_batch, private.forecast_assignment, private.batch_anchor
    TO polyrisk_batch_operator;
GRANT INSERT (id, closes_at) ON private.forecast_batch TO polyrisk_batch_operator;
GRANT INSERT (batch_id, forecaster_id, market_id, nonresponse_code)
    ON private.forecast_assignment TO polyrisk_batch_operator;
GRANT UPDATE (nonresponse_code) ON private.forecast_assignment TO polyrisk_batch_operator;
GRANT UPDATE (state, closed_at, revealed_at) ON private.forecast_batch TO polyrisk_batch_operator;
GRANT INSERT ON private.batch_anchor TO polyrisk_batch_operator;
GRANT SELECT (id, batch_id, forecaster_id, market_id, p, p_market, p_market_snapshot_id,
              submitted_at, receipt_hash, supersedes)
    ON private.forecast TO polyrisk_scorer;
GRANT SELECT (batch_id, forecaster_id, market_id, assigned_at, responded, responded_at, nonresponse_code)
    ON private.forecast_assignment TO polyrisk_scorer;
GRANT SELECT (id, closes_at, closed_at, revealed_at, state, created_at)
    ON private.forecast_batch TO polyrisk_scorer;
GRANT SELECT, INSERT ON private.forecast_score, private.forecaster_score_history TO polyrisk_scorer;


-- The subject context must still be active, within retention, and backed by a live cipher key.
CREATE OR REPLACE FUNCTION private.forecaster_is_current_subject(p_forecaster uuid)
RETURNS boolean
LANGUAGE sql STABLE SECURITY DEFINER
SET search_path = pg_catalog, private
AS $$
    SELECT EXISTS (
        SELECT 1
        FROM private.forecaster f
        JOIN private.subject s ON s.id = f.subject_id
        WHERE f.id = p_forecaster
          AND f.subject_id = private.current_subject()
          AND s.erased_at IS NULL
          AND s.key_destroyed_at IS NULL
          AND s.retention_until > statement_timestamp()
    )
$$;
REVOKE ALL ON FUNCTION private.forecaster_is_current_subject(uuid)
    FROM PUBLIC, polyrisk_forecast_api, polyrisk_batch_operator, polyrisk_scorer;
GRANT EXECUTE ON FUNCTION private.forecaster_is_current_subject(uuid) TO polyrisk_forecast_api;
REVOKE ALL ON FUNCTION private.forecast_batch_is_revealed(uuid)
    FROM PUBLIC, polyrisk_forecast_api, polyrisk_batch_operator, polyrisk_scorer;
GRANT EXECUTE ON FUNCTION private.forecast_batch_is_revealed(uuid) TO polyrisk_scorer;
REVOKE ALL ON FUNCTION private.forecast_batch_is_open(uuid)
    FROM PUBLIC, polyrisk_forecast_api, polyrisk_batch_operator, polyrisk_scorer;
GRANT EXECUTE ON FUNCTION private.forecast_batch_is_open(uuid) TO polyrisk_forecast_api;
REVOKE ALL ON FUNCTION private.submit_forecast(uuid,uuid,bigint,numeric,numeric,bigint,bytea,bytea,text,bigint)
    FROM PUBLIC, polyrisk_forecast_api, polyrisk_batch_operator, polyrisk_scorer;
GRANT EXECUTE ON FUNCTION private.submit_forecast(uuid,uuid,bigint,numeric,numeric,bigint,bytea,bytea,text,bigint)
    TO polyrisk_forecast_api;

-- Recreate reveal policies idempotently; RLS still filters rows in addition to column grants.
ALTER TABLE private.forecast ENABLE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS forecast_api_insert_open ON private.forecast;
DROP POLICY IF EXISTS scorer_reads_revealed_forecasts ON private.forecast;
CREATE POLICY scorer_reads_revealed_forecasts ON private.forecast
    FOR SELECT TO polyrisk_scorer
    USING (private.forecast_batch_is_revealed(batch_id));

ALTER TABLE private.forecast_assignment ENABLE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS batch_operator_manages_assignments ON private.forecast_assignment;
CREATE POLICY batch_operator_manages_assignments ON private.forecast_assignment
    FOR ALL TO polyrisk_batch_operator USING (true) WITH CHECK (true);
DROP POLICY IF EXISTS forecast_api_reads_own_assignments ON private.forecast_assignment;
CREATE POLICY forecast_api_reads_own_assignments ON private.forecast_assignment
    FOR SELECT TO polyrisk_forecast_api
    USING (private.forecaster_is_current_subject(forecaster_id));
DROP POLICY IF EXISTS scorer_reads_revealed_assignments ON private.forecast_assignment;
CREATE POLICY scorer_reads_revealed_assignments ON private.forecast_assignment
    FOR SELECT TO polyrisk_scorer
    USING (private.forecast_batch_is_revealed(batch_id));

-- A new assignment is always pending; only a successfully inserted forecast marks it responded.
CREATE OR REPLACE FUNCTION private.guard_forecast_assignment_insert()
RETURNS trigger LANGUAGE plpgsql
SET search_path = pg_catalog, private
AS $$
DECLARE v_state text; v_closes_at timestamptz;
BEGIN
    NEW.assigned_at := clock_timestamp();
    NEW.responded := false;
    NEW.responded_at := NULL;
    SELECT state, closes_at INTO v_state, v_closes_at
      FROM private.forecast_batch WHERE id = NEW.batch_id FOR UPDATE;
    IF NOT FOUND OR v_state <> 'open' OR NEW.assigned_at > v_closes_at THEN
        RAISE EXCEPTION 'assignation impossible : lot fermé, inconnu ou hors délai';
    END IF;
    RETURN NEW;
END $$;
REVOKE ALL ON FUNCTION private.guard_forecast_assignment_insert() FROM PUBLIC;

COMMIT;
