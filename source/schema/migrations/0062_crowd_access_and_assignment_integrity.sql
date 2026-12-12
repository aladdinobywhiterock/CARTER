-- POLYRISK v0.6.2 migration: Crowd privilege boundary + assignment state invariant.
-- Execute as the schema owner/DBA after schema_v0.6.sql. Test on a disposable PG16 database first.
BEGIN;

REVOKE CREATE ON SCHEMA public FROM PUBLIC;
-- Les futurs objets créés par ce propriétaire ne doivent jamais rendre PUBLIC implicite.
-- À exécuter comme propriétaire des objets (ou après SET ROLE vers ce propriétaire).
ALTER DEFAULT PRIVILEGES REVOKE ALL ON TABLES FROM PUBLIC;
ALTER DEFAULT PRIVILEGES REVOKE ALL ON SEQUENCES FROM PUBLIC;
ALTER DEFAULT PRIVILEGES REVOKE EXECUTE ON FUNCTIONS FROM PUBLIC;
ALTER DEFAULT PRIVILEGES IN SCHEMA market REVOKE ALL ON TABLES FROM PUBLIC;
ALTER DEFAULT PRIVILEGES IN SCHEMA private REVOKE ALL ON TABLES FROM PUBLIC;
ALTER DEFAULT PRIVILEGES IN SCHEMA market REVOKE ALL ON SEQUENCES FROM PUBLIC;
ALTER DEFAULT PRIVILEGES IN SCHEMA private REVOKE ALL ON SEQUENCES FROM PUBLIC;
ALTER DEFAULT PRIVILEGES IN SCHEMA market REVOKE EXECUTE ON FUNCTIONS FROM PUBLIC;
ALTER DEFAULT PRIVILEGES IN SCHEMA private REVOKE EXECUTE ON FUNCTIONS FROM PUBLIC;
ALTER DEFAULT PRIVILEGES IN SCHEMA market GRANT SELECT ON TABLES TO polyrisk_market_reader;


DO $$ BEGIN
  IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname='polyrisk_batch_operator') THEN
    CREATE ROLE polyrisk_batch_operator NOLOGIN;
  END IF;
END $$;

DO $$
BEGIN
  IF EXISTS (SELECT 1 FROM private.forecast_assignment
             WHERE responded AND nonresponse_code IS NOT NULL) THEN
    RAISE EXCEPTION 'migration 0062 bloquée : assignations déjà répondue ET nonresponse_code renseigné ; nettoyer après revue avant migration';
  END IF;
  IF NOT EXISTS (SELECT 1 FROM pg_constraint
                 WHERE conrelid='private.forecast_assignment'::regclass
                   AND conname='forecast_assignment_responded_no_nonresponse') THEN
    ALTER TABLE private.forecast_assignment
      ADD CONSTRAINT forecast_assignment_responded_no_nonresponse
      CHECK (NOT responded OR nonresponse_code IS NULL);
  END IF;
END $$;

CREATE OR REPLACE FUNCTION private.mark_forecast_assignment_responded()
RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    UPDATE private.forecast_assignment
       SET responded = true, responded_at = NEW.submitted_at, nonresponse_code = NULL
     WHERE batch_id = NEW.batch_id AND forecaster_id = NEW.forecaster_id
       AND market_id = NEW.market_id AND responded = false;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'impossible de marquer l''assignation comme répondue';
    END IF;
    RETURN NULL;
END $$;
ALTER FUNCTION private.mark_forecast_assignment_responded()
  SECURITY DEFINER SET search_path = pg_catalog, private;
ALTER FUNCTION private.guard_forecast_insert()
  SECURITY DEFINER SET search_path = pg_catalog, private, market;
ALTER FUNCTION private.guard_batch_anchor_insert()
  SECURITY DEFINER SET search_path = pg_catalog, private;
ALTER FUNCTION private.guard_forecast_batch_transition()
  SECURITY DEFINER SET search_path = pg_catalog, private;
REVOKE ALL ON FUNCTION private.mark_forecast_assignment_responded() FROM PUBLIC;
REVOKE ALL ON FUNCTION private.guard_forecast_insert() FROM PUBLIC;
REVOKE ALL ON FUNCTION private.guard_batch_anchor_insert() FROM PUBLIC;
REVOKE ALL ON FUNCTION private.guard_forecast_batch_transition() FROM PUBLIC;

GRANT USAGE ON SCHEMA private TO polyrisk_batch_operator, polyrisk_forecast_api;

CREATE OR REPLACE FUNCTION private.forecaster_is_current_subject(p_forecaster uuid)
RETURNS boolean LANGUAGE sql STABLE SECURITY DEFINER
SET search_path = pg_catalog, private AS $$
  SELECT EXISTS (SELECT 1 FROM private.forecaster f
    JOIN private.subject s ON s.id=f.subject_id
    WHERE f.id=p_forecaster AND f.subject_id=private.current_subject() AND s.erased_at IS NULL)
$$;
REVOKE ALL ON FUNCTION private.forecaster_is_current_subject(uuid) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION private.current_subject() TO polyrisk_forecast_api;
GRANT EXECUTE ON FUNCTION private.forecaster_is_current_subject(uuid) TO polyrisk_forecast_api;
REVOKE ALL ON private.subject FROM PUBLIC, polyrisk_forecast_api, polyrisk_batch_operator, polyrisk_scorer;
REVOKE SELECT (id, hmac_key_id, cipher_key_id, legal_basis, consent_at, retention_until, erased_at, key_destroyed_at, erasure_reference, created_at) ON private.subject FROM PUBLIC, polyrisk_forecast_api, polyrisk_batch_operator, polyrisk_scorer;
REVOKE ALL ON private.forecaster FROM polyrisk_forecast_api;

-- Remove all privileges left by the former broad role model before granting the narrow matrix.
REVOKE ALL ON private.forecast FROM PUBLIC, polyrisk_forecast_api, polyrisk_batch_operator;
REVOKE INSERT ON private.forecast FROM polyrisk_forecast_api;
-- Reset table-level privileges for ALL service roles (including grants left by older deployments).
-- Column-level INSERT/UPDATE privileges are revoked separately: PostgreSQL keeps them
-- independent from table-level REVOKE ALL.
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

-- Forecast rows are never directly writable by API/operator/scorer. The scorer gets SELECT only,
-- protected by the reveal RLS policy installed below.
REVOKE ALL ON private.forecast FROM PUBLIC, polyrisk_forecast_api, polyrisk_batch_operator, polyrisk_scorer;
REVOKE SELECT (id, batch_id, forecaster_id, market_id, p, p_market, p_market_snapshot_id,
               thesis_cipher, falsifiers_cipher, payload_key_id, submitted_at, receipt_hash, supersedes),
       INSERT (id, batch_id, forecaster_id, market_id, p, p_market, p_market_snapshot_id,
               thesis_cipher, falsifiers_cipher, payload_key_id, submitted_at, receipt_hash, supersedes),
       UPDATE (id, batch_id, forecaster_id, market_id, p, p_market, p_market_snapshot_id,
               thesis_cipher, falsifiers_cipher, payload_key_id, submitted_at, receipt_hash, supersedes)
    ON private.forecast FROM PUBLIC, polyrisk_forecast_api, polyrisk_batch_operator, polyrisk_scorer;

-- Reset column-level SELECT grants as well. The scorer never needs encrypted thesis/falsifiers or key IDs.
REVOKE SELECT (id, batch_id, forecaster_id, market_id, p, p_market, p_market_snapshot_id,
               thesis_cipher, falsifiers_cipher, payload_key_id, submitted_at, receipt_hash, supersedes)
    ON private.forecast FROM PUBLIC, polyrisk_forecast_api, polyrisk_batch_operator, polyrisk_scorer;
REVOKE SELECT (batch_id, forecaster_id, market_id, assigned_at, responded, responded_at, nonresponse_code)
    ON private.forecast_assignment FROM PUBLIC, polyrisk_forecast_api, polyrisk_batch_operator, polyrisk_scorer;
REVOKE SELECT (id, closes_at, closed_at, revealed_at, state, created_at)
    ON private.forecast_batch FROM PUBLIC, polyrisk_forecast_api, polyrisk_batch_operator, polyrisk_scorer;

REVOKE ALL ON private.forecaster FROM PUBLIC, polyrisk_forecast_api, polyrisk_batch_operator, polyrisk_scorer;
REVOKE SELECT (id, subject_id, handle_hmac, handle_hmac_key_id, handle_cipher, cipher_key_id, created_at, verified_at) ON private.forecaster FROM PUBLIC, polyrisk_forecast_api, polyrisk_batch_operator, polyrisk_scorer;
GRANT SELECT (id, created_at, verified_at) ON private.forecaster TO polyrisk_scorer;

REVOKE ALL ON private.forecast_score, private.forecaster_score_history
    FROM PUBLIC, polyrisk_forecast_api, polyrisk_batch_operator, polyrisk_scorer;
REVOKE SELECT (id, forecast_id, settlement_event_id, block_id, outcome_value, scoring_eligible, exclusion_reason, brier, log_loss, market_brier, scoring_version, scored_at), INSERT (id, forecast_id, settlement_event_id, block_id, outcome_value, scoring_eligible, exclusion_reason, brier, log_loss, market_brier, scoring_version, scored_at), UPDATE (id, forecast_id, settlement_event_id, block_id, outcome_value, scoring_eligible, exclusion_reason, brier, log_loss, market_brier, scoring_version, scored_at)
    ON private.forecast_score FROM PUBLIC, polyrisk_forecast_api, polyrisk_batch_operator, polyrisk_scorer;
REVOKE SELECT (forecaster_id, as_of, n_resolved, n_blocks, brier, log_loss, bss, bss_ci_low, bss_ci_high, scoring_version), INSERT (forecaster_id, as_of, n_resolved, n_blocks, brier, log_loss, bss, bss_ci_low, bss_ci_high, scoring_version), UPDATE (forecaster_id, as_of, n_resolved, n_blocks, brier, log_loss, bss, bss_ci_low, bss_ci_high, scoring_version)
    ON private.forecaster_score_history FROM PUBLIC, polyrisk_forecast_api, polyrisk_batch_operator, polyrisk_scorer;

-- API: metadata + own assignments (RLS), submission only through the definer function.
GRANT SELECT ON private.forecast_batch, private.forecast_assignment TO polyrisk_forecast_api;

-- Batch operator: narrow INSERT column lists and controlled state/non-response updates only.
GRANT SELECT ON private.forecast_batch, private.forecast_assignment, private.batch_anchor TO polyrisk_batch_operator;
GRANT INSERT (id, closes_at) ON private.forecast_batch TO polyrisk_batch_operator;
GRANT INSERT (batch_id, forecaster_id, market_id, nonresponse_code)
    ON private.forecast_assignment TO polyrisk_batch_operator;
GRANT UPDATE (nonresponse_code) ON private.forecast_assignment TO polyrisk_batch_operator;
GRANT UPDATE (state, closed_at, revealed_at) ON private.forecast_batch TO polyrisk_batch_operator;
GRANT INSERT ON private.batch_anchor TO polyrisk_batch_operator;

-- Scorer: read-only data after reveal; append-only inserts for scores/history.
GRANT SELECT (id, batch_id, forecaster_id, market_id, p, p_market, p_market_snapshot_id, submitted_at, receipt_hash, supersedes)
    ON private.forecast TO polyrisk_scorer;
GRANT SELECT (batch_id, forecaster_id, market_id, assigned_at, responded, responded_at, nonresponse_code)
    ON private.forecast_assignment TO polyrisk_scorer;
GRANT SELECT (id, closes_at, closed_at, revealed_at, state, created_at)
    ON private.forecast_batch TO polyrisk_scorer;
GRANT SELECT, INSERT ON private.forecast_score, private.forecaster_score_history TO polyrisk_scorer;

CREATE OR REPLACE FUNCTION private.forecast_batch_is_revealed(p_batch uuid)
RETURNS boolean LANGUAGE sql STABLE SECURITY DEFINER
SET search_path = pg_catalog, private AS $$
  SELECT EXISTS (SELECT 1 FROM private.forecast_batch b
    WHERE b.id=p_batch AND b.state IN ('revealed','scored')
      AND b.closed_at IS NOT NULL AND b.revealed_at IS NOT NULL)
$$;
REVOKE ALL ON FUNCTION private.forecast_batch_is_revealed(uuid) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION private.forecast_batch_is_revealed(uuid) TO polyrisk_scorer;

CREATE OR REPLACE FUNCTION private.forecast_batch_is_open(p_batch uuid)
RETURNS boolean LANGUAGE sql STABLE SECURITY DEFINER
SET search_path = pg_catalog, private AS $$
  SELECT EXISTS (SELECT 1 FROM private.forecast_batch b
    WHERE b.id=p_batch AND b.state='open' AND b.closes_at > statement_timestamp())
$$;
REVOKE ALL ON FUNCTION private.forecast_batch_is_open(uuid) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION private.forecast_batch_is_open(uuid) TO polyrisk_forecast_api;

-- API de soumission : renvoie un reçu minimal sans accorder SELECT/INSERT direct sur forecast.
CREATE OR REPLACE FUNCTION private.submit_forecast(
    p_batch_id uuid, p_forecaster_id uuid, p_market_id bigint,
    p_probability numeric, p_market_probability numeric, p_market_snapshot_id bigint,
    p_thesis_cipher bytea, p_falsifiers_cipher bytea, p_payload_key_id text,
    p_supersedes bigint DEFAULT NULL
)
RETURNS TABLE(forecast_id bigint, submitted_at timestamptz, receipt_hash text)
LANGUAGE plpgsql SECURITY DEFINER
SET search_path = pg_catalog, private, market
AS $$
DECLARE v_id bigint; v_submitted_at timestamptz; v_receipt_hash text;
BEGIN
    IF NOT private.forecaster_is_current_subject(p_forecaster_id) THEN
        RAISE EXCEPTION 'forecaster non autorisé pour le sujet authentifié';
    END IF;
    IF NOT private.forecast_batch_is_open(p_batch_id) THEN
        RAISE EXCEPTION 'lot fermé, inconnu ou hors délai';
    END IF;
    INSERT INTO private.forecast AS new_forecast
        (batch_id, forecaster_id, market_id, p, p_market, p_market_snapshot_id,
         thesis_cipher, falsifiers_cipher, payload_key_id, receipt_hash, supersedes)
    VALUES
        (p_batch_id, p_forecaster_id, p_market_id, p_probability, p_market_probability,
         p_market_snapshot_id, p_thesis_cipher, p_falsifiers_cipher, p_payload_key_id,
         repeat('0', 64), p_supersedes)
    RETURNING new_forecast.id, new_forecast.submitted_at, new_forecast.receipt_hash
         INTO v_id, v_submitted_at, v_receipt_hash;
    forecast_id := v_id;
    submitted_at := v_submitted_at;
    receipt_hash := v_receipt_hash;
    RETURN NEXT;
END $$;
REVOKE ALL ON FUNCTION private.submit_forecast(uuid,uuid,bigint,numeric,numeric,bigint,bytea,bytea,text,bigint) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION private.submit_forecast(uuid,uuid,bigint,numeric,numeric,bigint,bytea,bytea,text,bigint) TO polyrisk_forecast_api;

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
  FOR SELECT TO polyrisk_forecast_api USING (private.forecaster_is_current_subject(forecaster_id));
DROP POLICY IF EXISTS scorer_reads_revealed_assignments ON private.forecast_assignment;
CREATE POLICY scorer_reads_revealed_assignments ON private.forecast_assignment
  FOR SELECT TO polyrisk_scorer
  USING (private.forecast_batch_is_revealed(batch_id));

-- Révoquer les fonctions préexistantes de PUBLIC ; les GRANT ciblés ci-dessus sont conservés.
REVOKE EXECUTE ON ALL FUNCTIONS IN SCHEMA market, private FROM PUBLIC;

COMMIT;
