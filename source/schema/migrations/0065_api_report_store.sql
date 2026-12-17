-- POLYRISK v0.6.5 migration 0065
-- Persistance PostgreSQL des rapports API v1 conformément à ADR-0001.
-- Exécutée après schema_v0.6.sql, roles_v0.6.sql, 0062, 0063 et 0064
-- (registre tenant/sujet). Migration additive et rejouable.
--
-- Elle ajoute :
--   * deux colonnes à private.risk_report : tenant_id (périmètre locataire) et
--     score_id (alias de compatibilité API, unique) ;
--   * un résolveur d'identité étroit (SECURITY DEFINER), séparé du rôle de
--     stockage : polyrisk_identity_resolver ne lit pas les tables du registre,
--     il appelle seulement la fonction ;
--   * un rôle de stockage dédié polyrisk_report_store, sans SELECT sur les
--     tables du registre ni sur les tables de marché hors compute_env ;
--   * les policies RLS risk_report pour ce rôle, limitées par sujet ET locataire.
BEGIN;

DO $$
BEGIN
    IF to_regclass('private.risk_report') IS NULL THEN
        RAISE EXCEPTION 'migration 0065 exige private.risk_report (schema_v0.6.sql)';
    END IF;
    IF to_regclass('private.tenant_subject') IS NULL THEN
        RAISE EXCEPTION 'migration 0065 exige le registre tenant/sujet (migration 0064)';
    END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'polyrisk_identity_resolver') THEN
        CREATE ROLE polyrisk_identity_resolver NOLOGIN;
    END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'polyrisk_report_store') THEN
        CREATE ROLE polyrisk_report_store NOLOGIN;
    END IF;
END $$;

ALTER TABLE private.risk_report
    ADD COLUMN IF NOT EXISTS tenant_id uuid REFERENCES private.tenant(id);
ALTER TABLE private.risk_report
    ADD COLUMN IF NOT EXISTS score_id text;

-- La déduplication doit inclure le locataire : un même sujet peut être lié à
-- plusieurs locataires (registre 0064), et l'API ne doit jamais renvoyer le
-- rapport d'un autre locataire. La clé reste (sujet, as_of, version, hash),
-- préfixée par le locataire. NULLS NOT DISTINCT conserve le comportement des
-- rapports sans sujet.
DO $$
BEGIN
    IF EXISTS (
        SELECT 1
        FROM pg_indexes
        WHERE schemaname = 'private'
          AND indexname = 'risk_report_dedup'
          AND indexdef NOT LIKE '%tenant_id%'
    ) THEN
        DROP INDEX private.risk_report_dedup;
    END IF;
END $$;

CREATE UNIQUE INDEX IF NOT EXISTS risk_report_dedup
    ON private.risk_report (tenant_id, subject_id, as_of, formula_version, input_hash)
    NULLS NOT DISTINCT;

CREATE UNIQUE INDEX IF NOT EXISTS risk_report_score_id_uq
    ON private.risk_report (tenant_id, subject_id, score_id)
    WHERE score_id IS NOT NULL;

-- Contexte de session : le locataire est porté par un GUC distinct du sujet.
CREATE OR REPLACE FUNCTION private.current_tenant() RETURNS uuid
LANGUAGE sql STABLE AS $$
    SELECT NULLIF(current_setting('polyrisk.tenant_id', true), '')::uuid
$$;
REVOKE ALL ON FUNCTION private.current_tenant() FROM PUBLIC;
GRANT EXECUTE ON FUNCTION private.current_tenant()
    TO polyrisk_identity_resolver, polyrisk_report_store;

-- Résolution d'identité : chaînes opaques (issuer, tenant externe, sujet
-- externe) -> UUID internes. Refuse un tenant ou une liaison révoqués, un
-- sujet effacé, dont la clé est détruite ou dont la rétention est échue.
CREATE OR REPLACE FUNCTION private.resolve_api_identity(
    p_issuer text, p_external_tenant text, p_external_subject text
)
RETURNS TABLE(tenant_id uuid, subject_id uuid)
LANGUAGE sql STABLE SECURITY DEFINER
SET search_path = pg_catalog, private
AS $$
    SELECT t.id, s.id
    FROM private.tenant t
    JOIN private.tenant_subject ts ON ts.tenant_id = t.id
    JOIN private.subject s ON s.id = ts.subject_id
    WHERE t.issuer = p_issuer
      AND t.external_tenant = p_external_tenant
      AND ts.issuer_subject = p_external_subject
      AND t.revoked_at IS NULL
      AND ts.revoked_at IS NULL
      AND s.erased_at IS NULL
      AND s.key_destroyed_at IS NULL
      AND s.retention_until > statement_timestamp()
$$;
REVOKE ALL ON FUNCTION private.resolve_api_identity(text, text, text) FROM PUBLIC;

GRANT USAGE ON SCHEMA private TO polyrisk_identity_resolver, polyrisk_report_store;
GRANT EXECUTE ON FUNCTION private.current_subject() TO polyrisk_report_store;
GRANT EXECUTE ON FUNCTION private.current_tenant() TO polyrisk_report_store;
GRANT EXECUTE ON FUNCTION private.resolve_api_identity(text, text, text)
    TO polyrisk_identity_resolver;

-- Stockage des rapports : écrit dans risk_report, provenance et report_input.
GRANT USAGE ON SCHEMA market TO polyrisk_report_store;
GRANT SELECT ON market.compute_env TO polyrisk_report_store;

GRANT SELECT (id, subject_id, tenant_id, as_of, horizon, formula_version,
              input_hash, quality_status, results, score_id, created_at)
    ON private.risk_report TO polyrisk_report_store;
GRANT INSERT (id, subject_id, tenant_id, as_of, horizon, formula_version,
              input_hash, quality_status, results, score_id)
    ON private.risk_report TO polyrisk_report_store;
GRANT SELECT ON private.risk_report_provenance TO polyrisk_report_store;
GRANT INSERT ON private.risk_report_provenance, private.report_input
    TO polyrisk_report_store;

-- RLS risk_report : le rôle de stockage ne voit que le sujet ET le locataire
-- de sa session. Aucune lecture globale, aucun UPDATE/DELETE (non accordés).
DROP POLICY IF EXISTS report_store_read ON private.risk_report;
DROP POLICY IF EXISTS report_store_write ON private.risk_report;
CREATE POLICY report_store_read ON private.risk_report
    FOR SELECT TO polyrisk_report_store
    USING (subject_id = private.current_subject()
       AND tenant_id = private.current_tenant());
CREATE POLICY report_store_write ON private.risk_report
    FOR INSERT TO polyrisk_report_store
    WITH CHECK (subject_id = private.current_subject()
            AND tenant_id = private.current_tenant());

-- Les tables enfants portent la provenance et les références d'entrée : elles
-- doivent être isolées de la même manière que risk_report. Les rôles existants
-- gardent leurs droits antérieurs via des policies équivalentes.
ALTER TABLE private.risk_report_provenance ENABLE ROW LEVEL SECURITY;
ALTER TABLE private.report_input ENABLE ROW LEVEL SECURITY;

DROP POLICY IF EXISTS report_store_read ON private.risk_report_provenance;
DROP POLICY IF EXISTS report_store_write ON private.risk_report_provenance;
DROP POLICY IF EXISTS privacy_all ON private.risk_report_provenance;
DROP POLICY IF EXISTS engine_read ON private.risk_report_provenance;
DROP POLICY IF EXISTS engine_write ON private.risk_report_provenance;
CREATE POLICY report_store_read ON private.risk_report_provenance
    FOR SELECT TO polyrisk_report_store
    USING (EXISTS (
        SELECT 1 FROM private.risk_report r
        WHERE r.id = report_id
          AND r.subject_id = private.current_subject()
          AND r.tenant_id = private.current_tenant()
    ));
CREATE POLICY report_store_write ON private.risk_report_provenance
    FOR INSERT TO polyrisk_report_store
    WITH CHECK (EXISTS (
        SELECT 1 FROM private.risk_report r
        WHERE r.id = report_id
          AND r.subject_id = private.current_subject()
          AND r.tenant_id = private.current_tenant()
    ));
CREATE POLICY privacy_all ON private.risk_report_provenance
    FOR ALL TO polyrisk_privacy USING (true) WITH CHECK (true);
CREATE POLICY engine_write ON private.risk_report_provenance
    FOR INSERT TO polyrisk_engine
    WITH CHECK (EXISTS (
        SELECT 1 FROM private.risk_report r
        WHERE r.id = report_id
          AND r.subject_id IS NOT DISTINCT FROM private.current_subject()
    ));

DROP POLICY IF EXISTS report_store_read ON private.report_input;
DROP POLICY IF EXISTS report_store_write ON private.report_input;
DROP POLICY IF EXISTS privacy_all ON private.report_input;
DROP POLICY IF EXISTS engine_write ON private.report_input;
CREATE POLICY report_store_write ON private.report_input
    FOR INSERT TO polyrisk_report_store
    WITH CHECK (EXISTS (
        SELECT 1 FROM private.risk_report r
        WHERE r.id = report_id
          AND r.subject_id = private.current_subject()
          AND r.tenant_id = private.current_tenant()
    ));
CREATE POLICY privacy_all ON private.report_input
    FOR ALL TO polyrisk_privacy USING (true) WITH CHECK (true);
CREATE POLICY engine_write ON private.report_input
    FOR INSERT TO polyrisk_engine
    WITH CHECK (EXISTS (
        SELECT 1 FROM private.risk_report r
        WHERE r.id = report_id
          AND r.subject_id IS NOT DISTINCT FROM private.current_subject()
    ));

REVOKE ALL ON private.risk_report, private.risk_report_provenance, private.report_input
    FROM polyrisk_identity_resolver;
REVOKE ALL ON private.tenant, private.tenant_subject, private.subject
    FROM polyrisk_report_store;

COMMIT;
