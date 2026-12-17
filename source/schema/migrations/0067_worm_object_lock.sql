-- POLYRISK v0.6.6 migration 0067
-- DB-05 : stockage objet WORM (S3 Object Lock, mode COMPLIANCE) et chaîne de preuve.
-- Exécutée après schema_v0.6.sql, roles_v0.6.sql, 0062, 0063, 0064, 0065 et 0066.
-- Migration additive et rejouable.
--
-- Modèle de menace : le principal applicatif (polyrisk_report_store) et le rôle
-- de connexion de l'API sont supposés compromis. Ils peuvent écrire de nouvelles
-- entrées, mais ne peuvent pas modifier, supprimer ni réécrire une entrée déjà
-- verrouillée. La rétention est portée à la fois par l'objet S3 (Object Lock
-- COMPLIANCE, l'application ne peut ni l'écourter ni le supprimer) et par la
-- ligne `private.worm_entry` (aucun UPDATE, DELETE refusé avant échéance).
--
-- La chaîne de preuve est ordonnée par `seq` par rapport :
--   entry_hash = sha256(canonical(prev_hash, report_id, bucket, object_key,
--                                object_version_id, content_hash, manifest_hash,
--                                object_lock_mode, retain_until, locked_at))
-- Elle est calculée par trigger, donc non forgeable par le rôle applicatif.
BEGIN;

DO $$
BEGIN
    IF to_regclass('private.risk_report') IS NULL
       OR to_regclass('private.api_db_principal') IS NULL THEN
        RAISE EXCEPTION 'migration 0067 exige private.risk_report et le registre 0066';
    END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'polyrisk_report_store') THEN
        RAISE EXCEPTION 'migration 0067 exige le rôle polyrisk_report_store (migration 0065)';
    END IF;
END $$;

CREATE TABLE IF NOT EXISTS private.worm_entry (
    seq               bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    report_id         uuid NOT NULL REFERENCES private.risk_report(id) ON DELETE RESTRICT,
    tenant_id         uuid NOT NULL REFERENCES private.tenant(id),
    subject_id        uuid NOT NULL REFERENCES private.subject(id),
    bucket            text NOT NULL CHECK (length(bucket) BETWEEN 3 AND 63),
    object_key        text NOT NULL CHECK (length(object_key) BETWEEN 1 AND 1024),
    object_version_id text NOT NULL CHECK (length(object_version_id) BETWEEN 1 AND 1024),
    content_hash      text NOT NULL CHECK (content_hash ~ '^[0-9a-f]{64}$'),
    manifest_hash     text NOT NULL CHECK (manifest_hash ~ '^[0-9a-f]{64}$'),
    object_lock_mode  text NOT NULL CHECK (object_lock_mode = 'COMPLIANCE'),
    retain_until      timestamptz NOT NULL,
    locked_at         timestamptz NOT NULL DEFAULT statement_timestamp(),
    prev_hash         text,
    entry_hash        text NOT NULL CHECK (entry_hash ~ '^[0-9a-f]{64}$'),
    UNIQUE (bucket, object_key, object_version_id)
);

CREATE INDEX IF NOT EXISTS worm_entry_report_seq
    ON private.worm_entry (report_id, seq);

-- Chaîne de preuve calculée en base. Un INSERT concurrent pour le même rapport
-- est sérialisé par un verrou consultatif transactionnel, afin que `prev_hash`
-- désigne toujours l'entrée réellement précédente.
CREATE OR REPLACE FUNCTION private.worm_entry_chain()
RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER
SET search_path = pg_catalog, private, public
AS $$
DECLARE
    v_prev text;
    v_payload text;
    v_report private.risk_report%ROWTYPE;
    v_subject private.subject%ROWTYPE;
BEGIN
    IF NEW.object_lock_mode <> 'COMPLIANCE' THEN
        RAISE EXCEPTION 'WORM : seul le mode COMPLIANCE est accepté';
    END IF;
    IF NEW.retain_until <= NEW.locked_at THEN
        RAISE EXCEPTION 'WORM : la rétention doit être postérieure au verrouillage';
    END IF;
    SELECT * INTO v_report FROM private.risk_report r WHERE r.id = NEW.report_id;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'WORM : rapport inconnu';
    END IF;
    IF v_report.subject_id IS DISTINCT FROM NEW.subject_id
       OR v_report.tenant_id IS DISTINCT FROM NEW.tenant_id THEN
        RAISE EXCEPTION 'WORM : entrée non liée au rapport (sujet/locataire)';
    END IF;
    SELECT * INTO v_subject FROM private.subject s WHERE s.id = NEW.subject_id;
    IF NOT FOUND OR v_subject.erased_at IS NOT NULL THEN
        RAISE EXCEPTION 'WORM : sujet absent ou effacé';
    END IF;
    IF NEW.retain_until < v_subject.retention_until THEN
        RAISE EXCEPTION 'WORM : la rétention de l''objet ne peut précéder celle du sujet';
    END IF;
    PERFORM pg_advisory_xact_lock(hashtextextended(NEW.report_id::text, 0));
    SELECT e.entry_hash INTO v_prev
      FROM private.worm_entry e
     WHERE e.report_id = NEW.report_id
     ORDER BY e.seq DESC
     LIMIT 1;
    NEW.prev_hash := v_prev;
    v_payload := jsonb_build_object(
        'prev_hash', v_prev,
        'report_id', NEW.report_id::text,
        'bucket', NEW.bucket,
        'object_key', NEW.object_key,
        'object_version_id', NEW.object_version_id,
        'content_hash', NEW.content_hash,
        'manifest_hash', NEW.manifest_hash,
        'object_lock_mode', NEW.object_lock_mode,
        'retain_until', to_char(NEW.retain_until AT TIME ZONE 'UTC',
                                'YYYY-MM-DD"T"HH24:MI:SS.US"Z"'),
        'locked_at', to_char(NEW.locked_at AT TIME ZONE 'UTC',
                             'YYYY-MM-DD"T"HH24:MI:SS.US"Z"')
    )::text;
    NEW.entry_hash := encode(public.digest(convert_to(v_payload, 'UTF8'), 'sha256'), 'hex');
    RETURN NEW;
END $$;

DROP TRIGGER IF EXISTS worm_entry_chain_guard ON private.worm_entry;
CREATE TRIGGER worm_entry_chain_guard
BEFORE INSERT ON private.worm_entry
FOR EACH ROW EXECUTE FUNCTION private.worm_entry_chain();

-- Immuabilité : aucune modification. La suppression n'est possible qu'après
-- échéance de rétention ET après effacement/échéance du sujet (purge RGPD).
CREATE OR REPLACE FUNCTION private.guard_worm_entry_mutation()
RETURNS trigger LANGUAGE plpgsql
SET search_path = pg_catalog, private
AS $$
DECLARE
    v_erased_at timestamptz;
    v_retention timestamptz;
BEGIN
    IF TG_OP = 'UPDATE' THEN
        RAISE EXCEPTION 'WORM : entrée immuable, UPDATE interdit';
    END IF;
    SELECT s.erased_at, s.retention_until
      INTO v_erased_at, v_retention
      FROM private.subject s
     WHERE s.id = OLD.subject_id;
    IF OLD.retain_until > statement_timestamp() THEN
        RAISE EXCEPTION 'WORM : suppression refusée avant l''échéance de rétention';
    END IF;
    IF v_erased_at IS NULL AND v_retention > statement_timestamp() THEN
        RAISE EXCEPTION 'WORM : suppression refusée avant effacement ou échéance du sujet';
    END IF;
    RETURN OLD;
END $$;

DROP TRIGGER IF EXISTS worm_entry_immutable ON private.worm_entry;
CREATE TRIGGER worm_entry_immutable
BEFORE UPDATE OR DELETE ON private.worm_entry
FOR EACH ROW EXECUTE FUNCTION private.guard_worm_entry_mutation();

-- Accès du rôle de stockage : INSERT de nouvelles entrées, SELECT des siennes.
ALTER TABLE private.worm_entry ENABLE ROW LEVEL SECURITY;

REVOKE ALL ON private.worm_entry FROM PUBLIC;
REVOKE ALL ON private.worm_entry FROM polyrisk_report_store;
REVOKE ALL ON private.worm_entry FROM polyrisk_identity_resolver;

GRANT SELECT ON private.worm_entry TO polyrisk_report_store;
GRANT INSERT (report_id, tenant_id, subject_id, bucket, object_key,
              object_version_id, content_hash, manifest_hash,
              object_lock_mode, retain_until)
    ON private.worm_entry TO polyrisk_report_store;

DROP POLICY IF EXISTS report_store_read ON private.worm_entry;
DROP POLICY IF EXISTS report_store_write ON private.worm_entry;
CREATE POLICY report_store_read ON private.worm_entry
    FOR SELECT TO polyrisk_report_store
    USING (
        EXISTS (
            SELECT 1 FROM private.risk_report r
            WHERE r.id = report_id
              AND r.subject_id = private.current_db_subject()
              AND r.tenant_id = private.current_db_tenant()
        )
    );
CREATE POLICY report_store_write ON private.worm_entry
    FOR INSERT TO polyrisk_report_store
    WITH CHECK (
        subject_id = private.current_db_subject()
        AND tenant_id = private.current_db_tenant()
        AND EXISTS (
            SELECT 1 FROM private.risk_report r
            WHERE r.id = report_id
              AND r.subject_id = private.current_db_subject()
              AND r.tenant_id = private.current_db_tenant()
        )
    );

-- Vérification de la chaîne, sans écrire. Retourne une ligne par entrée avec
-- le hash recalculé et `ok` (chaîne continue, hash recalculé identique).
-- SECURITY INVOKER : la RLS du rôle appelant s'applique, un rôle de stockage
-- ne peut donc vérifier que les rapports de son identité.
CREATE OR REPLACE FUNCTION private.verify_worm_chain(p_report_id uuid)
RETURNS TABLE(seq bigint, entry_hash text, prev_hash text,
              recomputed_hash text, ok boolean)
LANGUAGE sql STABLE
SET search_path = pg_catalog, private
AS $$
    WITH ordered AS (
        SELECT e.*,
               lag(e.entry_hash) OVER (ORDER BY e.seq) AS expected_prev
          FROM private.worm_entry e
         WHERE e.report_id = p_report_id
    ), recomputed AS (
        SELECT o.*,
               encode(public.digest(convert_to(jsonb_build_object(
                   'prev_hash', o.expected_prev,
                   'report_id', o.report_id::text,
                   'bucket', o.bucket,
                   'object_key', o.object_key,
                   'object_version_id', o.object_version_id,
                   'content_hash', o.content_hash,
                   'manifest_hash', o.manifest_hash,
                   'object_lock_mode', o.object_lock_mode,
                   'retain_until', to_char(o.retain_until AT TIME ZONE 'UTC',
                                           'YYYY-MM-DD"T"HH24:MI:SS.US"Z"'),
                   'locked_at', to_char(o.locked_at AT TIME ZONE 'UTC',
                                        'YYYY-MM-DD"T"HH24:MI:SS.US"Z"')
               )::text, 'UTF8'), 'sha256'), 'hex') AS hash
          FROM ordered o
    )
    SELECT r.seq, r.entry_hash, r.expected_prev AS prev_hash, r.hash AS recomputed_hash,
           (r.hash = r.entry_hash
            AND r.prev_hash IS NOT DISTINCT FROM r.expected_prev) AS ok
      FROM recomputed r
     ORDER BY r.seq
$$;
REVOKE ALL ON FUNCTION private.verify_worm_chain(uuid) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION private.verify_worm_chain(uuid) TO polyrisk_report_store;

COMMIT;
