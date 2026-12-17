-- POLYRISK v0.6.6 migration 0066
-- SEC-02 : contexte RLS non forgeable pour la persistance API v1.
-- Exécutée après schema_v0.6.sql, roles_v0.6.sql, 0062, 0063, 0064 et 0065.
-- Migration additive et rejouable.
--
-- Modèle de menace : un rôle applicatif compromis (ou un service partagé) peut
-- exécuter du SQL arbitraire et donc définir n'importe quel GUC de session
-- (`polyrisk.tenant_id`, `polyrisk.subject_id`). Ces GUC ne peuvent pas servir
-- de preuve d'identité. La seule identité que le service ne peut pas choisir
-- est celle authentifiée par PostgreSQL à l'ouverture de la connexion :
-- `session_user`. La table `private.api_db_principal` lie ce rôle de connexion
-- (par ex. un rôle DB adossé à RDS IAM Auth) à un couple (tenant, sujet).
--
-- La migration :
--   * crée `private.api_db_principal` (gérée par le propriétaire du schéma,
--     aucun accès pour les rôles de service) ;
--   * crée `private.resolve_api_identity_for_session` qui n'accepte que
--     l'identité liée à `session_user` (et refuse la révocation, l'effacement,
--     la destruction de clé et la rétention échue) ;
--   * remplace les policies `report_store_*` pour lire le contexte via
--     `session_user` (`private.current_db_tenant()`/`current_db_subject()`),
--     jamais via les GUC ;
--   * retire au résolveur l'accès à l'ancien `resolve_api_identity` non lié à
--     `session_user`.
BEGIN;

DO $$
BEGIN
    IF to_regclass('private.risk_report') IS NULL
       OR to_regclass('private.tenant_subject') IS NULL
       OR to_regclass('private.subject') IS NULL THEN
        RAISE EXCEPTION 'migration 0066 exige le registre et la persistance API (migrations 0064-0065)';
    END IF;
    IF to_regprocedure('private.resolve_api_identity(text, text, text)') IS NULL THEN
        RAISE EXCEPTION 'migration 0066 exige private.resolve_api_identity (migration 0065)';
    END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'polyrisk_identity_resolver')
       OR NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'polyrisk_report_store') THEN
        RAISE EXCEPTION 'migration 0066 exige les rôles de la migration 0065';
    END IF;
END $$;

-- Un rôle de connexion = une identité (tenant, sujet). La liaison est
-- administrée par le propriétaire du schéma ; `revoked_at` la désactive sans
-- suppression (audit).
CREATE TABLE IF NOT EXISTS private.api_db_principal (
    role_name name PRIMARY KEY,
    tenant_id uuid NOT NULL REFERENCES private.tenant(id),
    subject_id uuid NOT NULL REFERENCES private.subject(id),
    created_at timestamptz NOT NULL DEFAULT statement_timestamp(),
    revoked_at timestamptz
);
ALTER TABLE private.api_db_principal ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON private.api_db_principal FROM PUBLIC;
REVOKE ALL ON private.api_db_principal
    FROM polyrisk_report_store, polyrisk_identity_resolver;

-- Identité liée au rôle de connexion authentifié par PostgreSQL.
CREATE OR REPLACE FUNCTION private.api_db_principal_identity()
RETURNS TABLE(tenant_id uuid, subject_id uuid)
LANGUAGE sql STABLE SECURITY DEFINER
SET search_path = pg_catalog, private
AS $$
    SELECT p.tenant_id, p.subject_id
    FROM private.api_db_principal p
    JOIN private.tenant t ON t.id = p.tenant_id
    JOIN private.tenant_subject ts
      ON ts.tenant_id = p.tenant_id AND ts.subject_id = p.subject_id
    JOIN private.subject s ON s.id = p.subject_id
    WHERE p.role_name = session_user::name
      AND p.revoked_at IS NULL
      AND t.revoked_at IS NULL
      AND ts.revoked_at IS NULL
      AND s.erased_at IS NULL
      AND s.key_destroyed_at IS NULL
      AND s.retention_until > statement_timestamp()
$$;
REVOKE ALL ON FUNCTION private.api_db_principal_identity() FROM PUBLIC;

CREATE OR REPLACE FUNCTION private.current_db_tenant() RETURNS uuid
LANGUAGE sql STABLE SECURITY DEFINER
SET search_path = pg_catalog, private
AS $$
    SELECT tenant_id FROM private.api_db_principal_identity()
$$;
REVOKE ALL ON FUNCTION private.current_db_tenant() FROM PUBLIC;

CREATE OR REPLACE FUNCTION private.current_db_subject() RETURNS uuid
LANGUAGE sql STABLE SECURITY DEFINER
SET search_path = pg_catalog, private
AS $$
    SELECT subject_id FROM private.api_db_principal_identity()
$$;
REVOKE ALL ON FUNCTION private.current_db_subject() FROM PUBLIC;

GRANT EXECUTE ON FUNCTION private.current_db_tenant() TO polyrisk_report_store;
GRANT EXECUTE ON FUNCTION private.current_db_subject() TO polyrisk_report_store;

-- Résolution d'identité : la chaîne (issuer, tenant externe, sujet externe)
-- n'est résolue que si elle correspond EXACTEMENT à l'identité liée à
-- `session_user`. Un service qui présenterait le JWT d'un autre tenant ou d'un
-- autre sujet sur cette connexion ne résout rien.
CREATE OR REPLACE FUNCTION private.resolve_api_identity_for_session(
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
    JOIN private.api_db_principal p
      ON p.tenant_id = t.id
     AND p.subject_id = s.id
     AND p.role_name = session_user::name
    WHERE t.issuer = p_issuer
      AND t.external_tenant = p_external_tenant
      AND ts.issuer_subject = p_external_subject
      AND p.revoked_at IS NULL
      AND t.revoked_at IS NULL
      AND ts.revoked_at IS NULL
      AND s.erased_at IS NULL
      AND s.key_destroyed_at IS NULL
      AND s.retention_until > statement_timestamp()
$$;
REVOKE ALL ON FUNCTION private.resolve_api_identity_for_session(text, text, text) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION private.resolve_api_identity_for_session(text, text, text)
    TO polyrisk_identity_resolver;

-- L'ancien résolveur, non lié à session_user, n'est plus accessible au
-- résolveur applicatif : il reste au propriétaire pour l'audit/historique.
REVOKE EXECUTE ON FUNCTION private.resolve_api_identity(text, text, text)
    FROM polyrisk_identity_resolver;

-- Policies du rôle de stockage : le contexte vient de session_user, les GUC
-- `polyrisk.tenant_id`/`polyrisk.subject_id` sont ignorés pour ce rôle.
DROP POLICY IF EXISTS report_store_read ON private.risk_report;
DROP POLICY IF EXISTS report_store_write ON private.risk_report;
CREATE POLICY report_store_read ON private.risk_report
    FOR SELECT TO polyrisk_report_store
    USING (subject_id = private.current_db_subject()
       AND tenant_id = private.current_db_tenant());
CREATE POLICY report_store_write ON private.risk_report
    FOR INSERT TO polyrisk_report_store
    WITH CHECK (subject_id = private.current_db_subject()
            AND tenant_id = private.current_db_tenant());

DROP POLICY IF EXISTS report_store_read ON private.risk_report_provenance;
DROP POLICY IF EXISTS report_store_write ON private.risk_report_provenance;
CREATE POLICY report_store_read ON private.risk_report_provenance
    FOR SELECT TO polyrisk_report_store
    USING (EXISTS (
        SELECT 1 FROM private.risk_report r
        WHERE r.id = report_id
          AND r.subject_id = private.current_db_subject()
          AND r.tenant_id = private.current_db_tenant()
    ));
CREATE POLICY report_store_write ON private.risk_report_provenance
    FOR INSERT TO polyrisk_report_store
    WITH CHECK (EXISTS (
        SELECT 1 FROM private.risk_report r
        WHERE r.id = report_id
          AND r.subject_id = private.current_db_subject()
          AND r.tenant_id = private.current_db_tenant()
    ));

DROP POLICY IF EXISTS report_store_read ON private.report_input;
DROP POLICY IF EXISTS report_store_write ON private.report_input;
CREATE POLICY report_store_write ON private.report_input
    FOR INSERT TO polyrisk_report_store
    WITH CHECK (EXISTS (
        SELECT 1 FROM private.risk_report r
        WHERE r.id = report_id
          AND r.subject_id = private.current_db_subject()
          AND r.tenant_id = private.current_db_tenant()
    ));

COMMIT;
