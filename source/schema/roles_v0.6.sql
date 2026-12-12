-- POLYRISK v0.6 — rôles à moindre privilège et isolation par sujet (RLS).
-- À appliquer APRÈS schema_v0.6.sql, par le rôle propriétaire des objets (non-superutilisateur en production).
--
-- Portée honnête : la RLS par GUC (`polyrisk.subject_id`) protège contre les BUGS applicatifs (requête sans filtre
-- de sujet), pas contre un service compromis : un rôle qui possède le droit de lecture peut positionner lui-même le
-- GUC. L'isolation contre un service compromis exige des connexions/rôles distincts par locataire ou un proxy.
-- Les rôles sont NOLOGIN : les comptes de service s'y rattachent par `GRANT polyrisk_xxx TO service_account`.
BEGIN;

DO $$
DECLARE r text;
BEGIN
    FOREACH r IN ARRAY ARRAY['polyrisk_market_reader','polyrisk_ingest','polyrisk_curator','polyrisk_engine',
                             'polyrisk_private_ingest','polyrisk_forecast_api','polyrisk_batch_operator','polyrisk_scorer','polyrisk_privacy']
    LOOP
        IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = r) THEN
            EXECUTE format('CREATE ROLE %I NOLOGIN', r);
        END IF;
    END LOOP;
END $$;

-- Rien par défaut : PUBLIC n'a ni table ni fonction des schémas applicatifs.
REVOKE ALL ON SCHEMA market, private FROM PUBLIC;
REVOKE CREATE ON SCHEMA public FROM PUBLIC;
REVOKE ALL ON ALL TABLES IN SCHEMA market, private FROM PUBLIC;
REVOKE ALL ON ALL SEQUENCES IN SCHEMA market, private FROM PUBLIC;
REVOKE EXECUTE ON ALL FUNCTIONS IN SCHEMA market, private FROM PUBLIC;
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
-- Les futurs référentiels du schéma market restent lisibles par les services de lecture.
ALTER DEFAULT PRIVILEGES IN SCHEMA market GRANT SELECT ON TABLES TO polyrisk_market_reader;


-- Fonctions de déclencheur qui écrivent dans une autre table ou lisent private.* : elles s'exécutent avec les droits
-- du propriétaire, avec un search_path figé, pour que les rôles de service n'aient pas besoin de ces droits.
ALTER FUNCTION market.audit_rules_version_close()              SECURITY DEFINER SET search_path = pg_catalog, market;
ALTER FUNCTION market.audit_market_terms_close()               SECURITY DEFINER SET search_path = pg_catalog, market;
ALTER FUNCTION market.audit_logical_constraint_status()        SECURITY DEFINER SET search_path = pg_catalog, market;
ALTER FUNCTION market.invalidate_constraint_on_member_change() SECURITY DEFINER SET search_path = pg_catalog, market;
ALTER FUNCTION market.invalidate_constraints_for_new_rules()   SECURITY DEFINER SET search_path = pg_catalog, market;
ALTER FUNCTION market.guard_rules_version_mutation()           SECURITY DEFINER SET search_path = pg_catalog, market, private;
ALTER FUNCTION market.guard_market_terms_mutation()            SECURITY DEFINER SET search_path = pg_catalog, market, private;
ALTER FUNCTION private.mark_forecast_assignment_responded()    SECURITY DEFINER SET search_path = pg_catalog, private;
ALTER FUNCTION private.guard_forecast_insert()                    SECURITY DEFINER SET search_path = pg_catalog, private, market;
ALTER FUNCTION private.guard_batch_anchor_insert()               SECURITY DEFINER SET search_path = pg_catalog, private;
ALTER FUNCTION private.guard_forecast_batch_transition()          SECURITY DEFINER SET search_path = pg_catalog, private;

CREATE OR REPLACE FUNCTION private.current_subject() RETURNS uuid
LANGUAGE sql STABLE AS $$ SELECT NULLIF(current_setting('polyrisk.subject_id', true), '')::uuid $$;

-- Lecture publique de marché -----------------------------------------------------------------
GRANT USAGE ON SCHEMA market TO polyrisk_market_reader, polyrisk_ingest, polyrisk_curator, polyrisk_engine,
      polyrisk_forecast_api, polyrisk_scorer, polyrisk_privacy;
GRANT SELECT ON ALL TABLES IN SCHEMA market TO polyrisk_market_reader;
GRANT EXECUTE ON FUNCTION market.jsonb_has_sensitive_key(jsonb) TO polyrisk_ingest;
-- Appelée par les déclencheurs différés de contraintes au COMMIT, sous l'identité de la session qui commit.
GRANT EXECUTE ON FUNCTION market.validate_logical_constraint(bigint) TO polyrisk_market_reader;
GRANT polyrisk_market_reader TO polyrisk_ingest, polyrisk_curator, polyrisk_engine, polyrisk_forecast_api, polyrisk_scorer;

-- Ingestion publique : écrit des observations, jamais de revue humaine ---------------------------
GRANT INSERT ON market.source_content, market.source_observation, market.event, market.event_platform_ref,
      market.market, market.outcome, market.market_terms_version, market.rules_version, market.effective_rules,
      market.quote_snapshot, market.book_snapshot, market.price_tick, market.platform_risk_snapshot,
      market.settlement_event, market.combo, market.combo_leg, market.compute_env TO polyrisk_ingest;
GRANT UPDATE (status, source_observation_id) ON market.market TO polyrisk_ingest;
GRANT UPDATE (valid_to) ON market.rules_version, market.market_terms_version TO polyrisk_ingest;

-- Curation : décisions humaines sur les contraintes et les blocs -------------------------------
GRANT INSERT, UPDATE ON market.logical_constraint, market.logical_constraint_member TO polyrisk_curator;
GRANT DELETE ON market.logical_constraint_member TO polyrisk_curator;
GRANT INSERT, UPDATE ON market.dependence_block, market.event_block TO polyrisk_curator;
GRANT UPDATE (exhaustiveness, exhaustiveness_evidence, exhaustiveness_snapshot_id) ON market.event_platform_ref TO polyrisk_curator;

-- Données privées ----------------------------------------------------------------------------
GRANT USAGE ON SCHEMA private TO polyrisk_engine, polyrisk_private_ingest, polyrisk_forecast_api,
      polyrisk_batch_operator, polyrisk_scorer, polyrisk_privacy;
GRANT EXECUTE ON FUNCTION private.current_subject() TO polyrisk_engine, polyrisk_private_ingest, polyrisk_privacy, polyrisk_forecast_api;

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
REVOKE ALL ON FUNCTION private.forecaster_is_current_subject(uuid) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION private.forecaster_is_current_subject(uuid) TO polyrisk_forecast_api;
-- Les gardes lisent l'état de rétention/clés du sujet, jamais d'autre donnée personnelle.
GRANT SELECT (id, hmac_key_id, cipher_key_id, retention_until, erased_at, key_destroyed_at)
      ON private.subject TO polyrisk_engine, polyrisk_private_ingest;
REVOKE ALL ON private.subject FROM PUBLIC, polyrisk_forecast_api, polyrisk_batch_operator, polyrisk_scorer;
REVOKE SELECT (id, hmac_key_id, cipher_key_id, legal_basis, consent_at, retention_until, erased_at, key_destroyed_at, erasure_reference, created_at) ON private.subject FROM PUBLIC, polyrisk_forecast_api, polyrisk_batch_operator, polyrisk_scorer;
REVOKE ALL ON private.forecaster FROM polyrisk_forecast_api;

GRANT INSERT ON private.personal_source_snapshot, private.subject_wallet, private.position_snapshot,
      private.combo_position_snapshot, private.platform_exposure_snapshot TO polyrisk_private_ingest;
GRANT SELECT ON private.position_snapshot, private.combo_position_snapshot, private.platform_exposure_snapshot,
      private.risk_report TO polyrisk_engine;
GRANT INSERT ON private.risk_report, private.risk_report_provenance, private.report_input TO polyrisk_engine;

-- Séparation des responsabilités du Crowd :
-- * forecast_api : lit les métadonnées des lots et ses propres assignations via RLS ; soumet par submit_forecast().
--   aucun accès direct en lecture/écriture au contenu des prévisions, aux assignations d'autrui ni aux ancrages.
-- * batch_operator : crée/ferme/ancre les lots et gère les assignations ; ne lit jamais le contenu des prévisions.
-- * scorer : lit les prévisions uniquement après état revealed/scored (RLS ci-dessous).
-- Les REVOKE explicites rendent le script sûr en ré-exécution après un ancien modèle de grants plus large.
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
RETURNS boolean
LANGUAGE sql
STABLE
SECURITY DEFINER
SET search_path = pg_catalog, private
AS $$
    SELECT EXISTS (
        SELECT 1 FROM private.forecast_batch b
        WHERE b.id = p_batch AND b.state IN ('revealed','scored')
          AND b.closed_at IS NOT NULL AND b.revealed_at IS NOT NULL
    )
$$;
REVOKE ALL ON FUNCTION private.forecast_batch_is_revealed(uuid) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION private.forecast_batch_is_revealed(uuid) TO polyrisk_scorer;

CREATE OR REPLACE FUNCTION private.forecast_batch_is_open(p_batch uuid)
RETURNS boolean
LANGUAGE sql
STABLE
SECURITY DEFINER
SET search_path = pg_catalog, private
AS $$
    SELECT EXISTS (
        SELECT 1 FROM private.forecast_batch b
        WHERE b.id = p_batch AND b.state = 'open' AND b.closes_at > statement_timestamp()
    )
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
REVOKE ALL ON FUNCTION private.mark_forecast_assignment_responded() FROM PUBLIC;
REVOKE ALL ON FUNCTION private.guard_forecast_insert() FROM PUBLIC;
REVOKE ALL ON FUNCTION private.guard_batch_anchor_insert() FROM PUBLIC;
REVOKE ALL ON FUNCTION private.guard_forecast_batch_transition() FROM PUBLIC;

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

-- Effacement : seul rôle à pouvoir supprimer, toujours sous le contrôle des gardes de rétention ------
GRANT SELECT, DELETE ON private.subject TO polyrisk_privacy;
GRANT UPDATE (erased_at, key_destroyed_at, erasure_reference) ON private.subject TO polyrisk_privacy;
GRANT SELECT, DELETE ON private.personal_source_snapshot, private.subject_wallet, private.position_snapshot,
      private.combo_position_snapshot, private.platform_exposure_snapshot, private.risk_report,
      private.risk_report_provenance, private.report_input TO polyrisk_privacy;

-- Révocation explicite : aucune permission héritée par PUBLIC ou par les services non autorisés.
REVOKE ALL ON private.forecast FROM PUBLIC, polyrisk_forecast_api, polyrisk_batch_operator;
REVOKE INSERT ON private.forecast FROM polyrisk_forecast_api;
REVOKE ALL ON private.forecast_assignment FROM PUBLIC, polyrisk_forecast_api;
GRANT SELECT ON private.forecast_assignment TO polyrisk_forecast_api;
REVOKE ALL ON private.batch_anchor FROM PUBLIC, polyrisk_forecast_api, polyrisk_scorer;
GRANT SELECT, INSERT ON private.batch_anchor TO polyrisk_batch_operator;
REVOKE ALL ON private.forecast_score FROM PUBLIC, polyrisk_forecast_api, polyrisk_batch_operator;
REVOKE ALL ON private.forecaster_score_history FROM PUBLIC, polyrisk_forecast_api, polyrisk_batch_operator;

-- RLS : isolation par sujet pour les tables de données personnelles (bugs applicatifs, voir en-tête) -----
DO $$
DECLARE t text;
BEGIN
    FOREACH t IN ARRAY ARRAY['private.personal_source_snapshot','private.subject_wallet','private.position_snapshot',
                             'private.combo_position_snapshot','private.platform_exposure_snapshot']
    LOOP
        EXECUTE format('ALTER TABLE %s ENABLE ROW LEVEL SECURITY', t);
        EXECUTE format('DROP POLICY IF EXISTS engine_read ON %s', t);
        EXECUTE format('DROP POLICY IF EXISTS ingest_write ON %s', t);
        EXECUTE format('DROP POLICY IF EXISTS privacy_all ON %s', t);
        EXECUTE format('CREATE POLICY engine_read ON %s FOR SELECT TO polyrisk_engine USING (subject_id = private.current_subject())', t);
        EXECUTE format('CREATE POLICY ingest_write ON %s FOR INSERT TO polyrisk_private_ingest WITH CHECK (subject_id = private.current_subject())', t);
        EXECUTE format('CREATE POLICY privacy_all ON %s FOR ALL TO polyrisk_privacy USING (true) WITH CHECK (true)', t);
    END LOOP;
END $$;
ALTER TABLE private.risk_report ENABLE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS engine_read ON private.risk_report;
DROP POLICY IF EXISTS engine_write ON private.risk_report;
DROP POLICY IF EXISTS privacy_all ON private.risk_report;
CREATE POLICY engine_read  ON private.risk_report FOR SELECT TO polyrisk_engine
    USING (subject_id IS NOT DISTINCT FROM private.current_subject());
CREATE POLICY engine_write ON private.risk_report FOR INSERT TO polyrisk_engine
    WITH CHECK (subject_id IS NOT DISTINCT FROM private.current_subject());
CREATE POLICY privacy_all  ON private.risk_report FOR ALL TO polyrisk_privacy USING (true) WITH CHECK (true);

-- Aucune fonction applicative de market/private n'est exécutable par PUBLIC.
-- Les fonctions nécessaires ont reçu plus haut un GRANT ciblé par rôle.
REVOKE EXECUTE ON ALL FUNCTIONS IN SCHEMA market, private FROM PUBLIC;

COMMIT;
