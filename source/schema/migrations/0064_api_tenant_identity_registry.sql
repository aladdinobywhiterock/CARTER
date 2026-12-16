-- POLYRISK API persistence: tenant and external-subject identity registry.
-- PostgreSQL 16. Additive migration; execute as schema owner after schema_v0.6.sql
-- and roles_v0.6.sql. No API role receives access to this registry by this migration.
BEGIN;

DO $$
BEGIN
    IF to_regclass('private.subject') IS NULL THEN
        RAISE EXCEPTION 'migration 0064 requires private.subject from schema_v0.6.sql';
    END IF;
END $$;

CREATE TABLE IF NOT EXISTS private.tenant (
    id              uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    issuer          text NOT NULL,
    external_tenant text NOT NULL,
    created_at      timestamptz NOT NULL DEFAULT now(),
    revoked_at      timestamptz,
    CONSTRAINT tenant_issuer_nonempty CHECK (length(trim(issuer)) > 0),
    CONSTRAINT tenant_external_id_nonempty CHECK (length(trim(external_tenant)) > 0),
    CONSTRAINT tenant_issuer_external_unique UNIQUE (issuer, external_tenant),
    CONSTRAINT tenant_revocation_after_creation CHECK (revoked_at IS NULL OR revoked_at >= created_at)
);

CREATE TABLE IF NOT EXISTS private.tenant_subject (
    id               uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id        uuid NOT NULL REFERENCES private.tenant(id) ON DELETE RESTRICT,
    subject_id       uuid NOT NULL REFERENCES private.subject(id) ON DELETE RESTRICT,
    issuer_subject   text NOT NULL,
    created_at       timestamptz NOT NULL DEFAULT now(),
    revoked_at       timestamptz,
    CONSTRAINT tenant_subject_external_nonempty CHECK (length(trim(issuer_subject)) > 0),
    CONSTRAINT tenant_subject_identity_unique UNIQUE (tenant_id, issuer_subject),
    CONSTRAINT tenant_subject_revocation_after_creation CHECK (revoked_at IS NULL OR revoked_at >= created_at)
);

CREATE INDEX IF NOT EXISTS tenant_subject_subject_idx
    ON private.tenant_subject (subject_id);
CREATE INDEX IF NOT EXISTS tenant_subject_active_lookup_idx
    ON private.tenant_subject (tenant_id, issuer_subject)
    WHERE revoked_at IS NULL;

COMMENT ON TABLE private.tenant IS
    'Registre interne des tenants ; external_tenant est opaque et ne doit jamais être converti en UUID.';
COMMENT ON TABLE private.tenant_subject IS
    'Liaison tenant + identifiant sujet émis par un issuer vers private.subject.id ; révocation conservée pour audit.';

-- Défense en profondeur : aucun droit implicite ou direct pour les rôles applicatifs.
REVOKE ALL ON private.tenant, private.tenant_subject FROM PUBLIC;
REVOKE ALL ON private.tenant, private.tenant_subject
    FROM polyrisk_forecast_api, polyrisk_batch_operator, polyrisk_scorer,
         polyrisk_ingest, polyrisk_curator, polyrisk_engine, polyrisk_private_ingest,
         polyrisk_market_reader, polyrisk_privacy;

COMMIT;
