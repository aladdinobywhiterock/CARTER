-- POLYRISK v0.6 — cible PostgreSQL 16, installation neuve (patch de v0.5 ; correctifs marqués « v0.6 F-sNN »).
-- Les données de marché rejouables sont dans market.* ; les données personnelles
-- et rapports liés à un sujet sont dans private.* et doivent être purgeables.
-- IMPORTANT : ce fichier est un schéma cible, pas une migration automatique v0.4.
-- Voir MIGRATION_GUIDE.md avant tout transfert de données existantes.

BEGIN;
CREATE EXTENSION IF NOT EXISTS btree_gist;
CREATE EXTENSION IF NOT EXISTS pgcrypto WITH SCHEMA public;
CREATE SCHEMA IF NOT EXISTS market;
CREATE SCHEMA IF NOT EXISTS private;

-- Défense en profondeur : les paramètres de requête persistés dans market.*
-- ne doivent pas contenir de clés identifiantes. L'ingestion doit en plus utiliser
-- une allowlist de champs ; ce contrôle SQL ne peut pas reconnaître une adresse
-- dissimulée dans une valeur arbitraire.
-- v0.6 F-s02 : (1) `token_id`/`asset_id` (identifiants publics CLOB) ne sont plus refusés par le motif « token » ;
-- (2) clés supplémentaires (owner, maker, taker, trader, funder, proxy, session, password, bearer, api_key, private) ;
-- (3) les VALEURS sont aussi contrôlées : adresse EVM (0x + 40 hex, hors identifiants de 64 hex) ou e-mail.
-- Cela reste une défense en profondeur : l'allowlist de champs côté ingestion est le contrôle principal.
CREATE OR REPLACE FUNCTION market.jsonb_has_sensitive_key(p jsonb)
RETURNS boolean LANGUAGE plpgsql IMMUTABLE PARALLEL SAFE AS $$
DECLARE item record; v text;
BEGIN
    IF p IS NULL THEN RETURN false; END IF;
    IF jsonb_typeof(p) = 'object' THEN
        FOR item IN SELECT key, value FROM jsonb_each(p) LOOP
            IF (lower(item.key) ~ '(wallet|address|account|user|subject|email|phone|cookie|signature|secret|token|owner|maker|taker|trader|funder|proxy|session|password|bearer|api_?key|private)'
                AND lower(item.key) !~ '^(clob_?)?(token|asset)_?ids?$')
               OR market.jsonb_has_sensitive_key(item.value) THEN
                RETURN true;
            END IF;
        END LOOP;
    ELSIF jsonb_typeof(p) = 'array' THEN
        FOR item IN SELECT value FROM jsonb_array_elements(p) LOOP
            IF market.jsonb_has_sensitive_key(item.value) THEN
                RETURN true;
            END IF;
        END LOOP;
    ELSIF jsonb_typeof(p) = 'string' THEN
        v := p #>> '{}';
        IF v ~ '(^|[^0-9a-fA-F])0x[0-9a-fA-F]{40}([^0-9a-fA-F]|$)'
           OR v ~ '[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}' THEN
            RETURN true;
        END IF;
    END IF;
    RETURN false;
END $$;

-- ---------------------------------------------------------------------------
-- Métadonnées de marché et sources non personnelles
-- ---------------------------------------------------------------------------
CREATE TABLE market.source_content (
    content_hash       text PRIMARY KEY,
    payload_uri        text NOT NULL,
    payload_bytes      bigint NOT NULL CHECK (payload_bytes >= 0),
    content_type       text NOT NULL,
    CHECK (content_hash ~ '^[0-9a-f]{64}$')
);

-- Une observation porte la provenance ; le même contenu peut être réutilisé
-- depuis plusieurs endpoints ou à plusieurs instants sans dupliquer l'objet.
CREATE TABLE market.source_observation (
    id                 bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    platform           text NOT NULL,
    endpoint           text NOT NULL,
    api_version        text NOT NULL,
    content_hash       text NOT NULL REFERENCES market.source_content(content_hash),
    request_hash       text NOT NULL,
    request_params     jsonb NOT NULL DEFAULT '{}'::jsonb, -- paramètres publics allowlistés uniquement
    source_ts          timestamptz,
    observed_at        timestamptz NOT NULL,
    CHECK (NOT market.jsonb_has_sensitive_key(request_params)),
    UNIQUE (platform, endpoint, content_hash, observed_at, request_hash)
);

CREATE TABLE market.event (
    id                 bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    title              text NOT NULL,
    created_at         timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE market.event_platform_ref (
    event_id           bigint NOT NULL REFERENCES market.event,
    platform           text NOT NULL,
    platform_event_id  text NOT NULL,
    neg_risk           boolean NOT NULL DEFAULT false,
    exhaustiveness     text NOT NULL DEFAULT 'unknown'
        CHECK (exhaustiveness IN ('explicit_complete','has_other','unknown')),
    exhaustiveness_evidence text,
    exhaustiveness_snapshot_id bigint REFERENCES market.source_observation,
    source_observation_id bigint REFERENCES market.source_observation,
    CHECK ((exhaustiveness = 'unknown' AND exhaustiveness_evidence IS NULL) OR
           (exhaustiveness <> 'unknown' AND NULLIF(trim(exhaustiveness_evidence),'') IS NOT NULL AND
            exhaustiveness_snapshot_id IS NOT NULL)),
    PRIMARY KEY (platform, platform_event_id),
    UNIQUE (event_id, platform)
);

CREATE TABLE market.market (
    id                    bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    event_id              bigint NOT NULL REFERENCES market.event,
    platform              text NOT NULL,
    platform_market_id    text NOT NULL,
    question              text NOT NULL,
    category              text,
    is_other_outcome      boolean NOT NULL DEFAULT false,
    opened_at             timestamptz,
    scheduled_end         timestamptz,
    resolution_source     text,
    status                text NOT NULL CHECK (status IN
        ('open','closed','proposed','disputed','resolved','voided')),
    source_observation_id bigint REFERENCES market.source_observation,
    UNIQUE (platform, platform_market_id),
    FOREIGN KEY (event_id, platform) REFERENCES market.event_platform_ref(event_id, platform)
);

CREATE TABLE market.outcome (
    id          bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    market_id   bigint NOT NULL REFERENCES market.market,
    token_id    text NOT NULL,
    side        smallint NOT NULL CHECK (side IN (-1, 1)),
    UNIQUE (market_id, side),
    UNIQUE (market_id, token_id)
);

-- Conditions économiques et convention de prix versionnées : les formules ne lisent
-- jamais une valeur courante si l'instant de calcul est historique.
CREATE TABLE market.market_terms_version (
    id                    bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    market_id             bigint NOT NULL REFERENCES market.market,
    valid_from             timestamptz NOT NULL,
    valid_to               timestamptz,
    tick_size              numeric(18,10) CHECK (tick_size IS NULL OR tick_size > 0),
    fee_rate               numeric(18,10) CHECK (fee_rate IS NULL OR fee_rate >= 0),
    fee_category           text,
    collateral_unit        text,
    contract_set           text,
    p_basis                text CHECK (p_basis IS NULL OR p_basis IN ('mid','bid','ask','last','user')),
    source_observation_id  bigint NOT NULL REFERENCES market.source_observation,
    terms_hash             text NOT NULL CHECK (terms_hash ~ '^[0-9a-f]{64}$'),
    CHECK (valid_to IS NULL OR valid_to > valid_from),
    UNIQUE (market_id, valid_from)
);
ALTER TABLE market.market_terms_version
    ADD CONSTRAINT market_terms_no_overlap
    EXCLUDE USING gist (
        market_id WITH =,
        tstzrange(valid_from, COALESCE(valid_to, 'infinity'::timestamptz), '[)') WITH &&
    );

CREATE TABLE market.rules_version (
    id              bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    market_id       bigint NOT NULL REFERENCES market.market,
    kind            text NOT NULL CHECK (kind IN ('original','amendment','additional_context')),
    rules_text      text NOT NULL,
    rules_text_nfkc text NOT NULL,
    offset_map      jsonb NOT NULL DEFAULT '[]'::jsonb,
    priority        smallint NOT NULL DEFAULT 0, -- ordre des additional_context, stable et versionné
    rules_hash      text NOT NULL,
    snapshot_id     bigint NOT NULL REFERENCES market.source_observation,
    valid_from      timestamptz NOT NULL,
    valid_to        timestamptz,
    CHECK (valid_to IS NULL OR valid_to > valid_from),
    UNIQUE (market_id, rules_hash, valid_from),
    UNIQUE (id, market_id)
);

-- Les versions qui remplacent les règles ne peuvent pas se chevaucher.
-- additional_context est additif et peut être simultané à une version de base.
ALTER TABLE market.rules_version
    ADD CONSTRAINT rules_replacing_versions_no_overlap
    EXCLUDE USING gist (
        market_id WITH =,
        tstzrange(valid_from, COALESCE(valid_to, 'infinity'::timestamptz), '[)') WITH &&
    ) WHERE (kind IN ('original','amendment'));

CREATE TABLE market.effective_rules (
    id                       bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    market_id                bigint NOT NULL REFERENCES market.market,
    as_of                    timestamptz NOT NULL,
    rules_text               text NOT NULL,
    rules_hash               text NOT NULL,
    component_version_ids    bigint[] NOT NULL CHECK (cardinality(component_version_ids) > 0),
    created_at               timestamptz NOT NULL DEFAULT now(),
    UNIQUE (market_id, as_of),
    UNIQUE (market_id, rules_hash, as_of)
);


-- Les enregistrements de source, de règles et de règlement sont append-only.
-- Une correction est un nouvel enregistrement, jamais un UPDATE destructif.
CREATE OR REPLACE FUNCTION market.reject_append_only_mutation()
RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    RAISE EXCEPTION 'table append-only : % interdit sur %.%', TG_OP, TG_TABLE_SCHEMA, TG_TABLE_NAME;
END $$;

CREATE TRIGGER source_content_append_only
BEFORE UPDATE OR DELETE ON market.source_content
FOR EACH ROW EXECUTE FUNCTION market.reject_append_only_mutation();
CREATE TRIGGER source_observation_append_only
BEFORE UPDATE OR DELETE ON market.source_observation
FOR EACH ROW EXECUTE FUNCTION market.reject_append_only_mutation();
CREATE OR REPLACE FUNCTION market.guard_rules_version_mutation()
RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF TG_OP = 'DELETE' THEN
        RAISE EXCEPTION 'version de règles append-only : DELETE interdit';
    END IF;
    IF (to_jsonb(NEW) - 'valid_to') IS DISTINCT FROM (to_jsonb(OLD) - 'valid_to')
       OR OLD.valid_to IS NOT NULL OR NEW.valid_to IS NULL
       OR NEW.valid_to <= OLD.valid_from THEN
        RAISE EXCEPTION 'contenu/version de règles immuable ; seule la clôture valid_to NULL -> date est autorisée une fois';
    END IF;
    IF EXISTS (
        SELECT 1 FROM private.report_input ri JOIN private.risk_report rr ON rr.id = ri.report_id
        WHERE ri.kind = 'rules_version' AND ri.ref_id = OLD.id::text AND rr.as_of >= NEW.valid_to
    ) THEN
        RAISE EXCEPTION 'clôture refusée : un rapport publié référence cette version après valid_to';
    END IF;
    IF EXISTS (
        SELECT 1 FROM market.effective_rules er
        WHERE OLD.id = ANY(er.component_version_ids) AND er.as_of >= NEW.valid_to
    ) THEN
        RAISE EXCEPTION 'clôture refusée : des effective_rules publiées utilisent cette version après valid_to';
    END IF;
    RETURN NEW;
END $$;
CREATE TRIGGER rules_version_guard_mutation
BEFORE UPDATE OR DELETE ON market.rules_version
FOR EACH ROW EXECUTE FUNCTION market.guard_rules_version_mutation();

CREATE TABLE market.rules_version_close_event (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    rules_version_id bigint NOT NULL REFERENCES market.rules_version,
    valid_to timestamptz NOT NULL,
    closed_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    closed_by text
);
CREATE OR REPLACE FUNCTION market.audit_rules_version_close()
RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF OLD.valid_to IS NULL AND NEW.valid_to IS NOT NULL THEN
        INSERT INTO market.rules_version_close_event(rules_version_id, valid_to)
        VALUES (NEW.id, NEW.valid_to);
    END IF;
    RETURN NEW;
END $$;
CREATE TRIGGER rules_version_close_audit
AFTER UPDATE OF valid_to ON market.rules_version
FOR EACH ROW EXECUTE FUNCTION market.audit_rules_version_close();
CREATE TRIGGER rules_version_close_event_append_only
BEFORE UPDATE OR DELETE ON market.rules_version_close_event
FOR EACH ROW EXECUTE FUNCTION market.reject_append_only_mutation();
CREATE TRIGGER effective_rules_append_only
BEFORE UPDATE OR DELETE ON market.effective_rules
FOR EACH ROW EXECUTE FUNCTION market.reject_append_only_mutation();

CREATE OR REPLACE FUNCTION market.guard_market_terms_mutation()
RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF TG_OP = 'DELETE' THEN
        RAISE EXCEPTION 'market_terms_version append-only : DELETE interdit';
    END IF;
    IF (to_jsonb(NEW) - 'valid_to') IS DISTINCT FROM (to_jsonb(OLD) - 'valid_to')
       OR OLD.valid_to IS NOT NULL OR NEW.valid_to IS NULL OR NEW.valid_to <= OLD.valid_from THEN
        RAISE EXCEPTION 'conditions économiques immuables ; seule la clôture valid_to NULL -> date est autorisée';
    END IF;
    IF EXISTS (
        SELECT 1 FROM private.report_input ri JOIN private.risk_report rr ON rr.id = ri.report_id
        WHERE ri.kind = 'market_terms_version' AND ri.ref_id = OLD.id::text AND rr.as_of >= NEW.valid_to
    ) THEN
        RAISE EXCEPTION 'clôture refusée : un rapport publié référence ces conditions après valid_to';
    END IF;
    RETURN NEW;
END $$;
CREATE TRIGGER market_terms_guard_mutation
BEFORE UPDATE OR DELETE ON market.market_terms_version
FOR EACH ROW EXECUTE FUNCTION market.guard_market_terms_mutation();

CREATE TABLE market.market_terms_close_event (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    terms_version_id bigint NOT NULL REFERENCES market.market_terms_version,
    valid_to timestamptz NOT NULL,
    closed_at timestamptz NOT NULL DEFAULT clock_timestamp()
);
CREATE OR REPLACE FUNCTION market.audit_market_terms_close()
RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF OLD.valid_to IS NULL AND NEW.valid_to IS NOT NULL THEN
        INSERT INTO market.market_terms_close_event(terms_version_id, valid_to)
        VALUES (NEW.id, NEW.valid_to);
    END IF;
    RETURN NEW;
END $$;
CREATE TRIGGER market_terms_close_audit
AFTER UPDATE OF valid_to ON market.market_terms_version
FOR EACH ROW EXECUTE FUNCTION market.audit_market_terms_close();
CREATE TRIGGER market_terms_close_event_append_only
BEFORE UPDATE OR DELETE ON market.market_terms_close_event
FOR EACH ROW EXECUTE FUNCTION market.reject_append_only_mutation();

CREATE OR REPLACE FUNCTION market.validate_rules_version_hash()
RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE expected_hash text;
BEGIN
    expected_hash := encode(public.digest(convert_to(NEW.rules_text_nfkc, 'UTF8'), 'sha256'), 'hex');
    IF lower(NEW.rules_hash) <> expected_hash THEN
        RAISE EXCEPTION 'rules_hash doit être le SHA-256 du texte NFKC';
    END IF;
    RETURN NEW;
END $$;
CREATE TRIGGER rules_version_hash_guard
BEFORE INSERT ON market.rules_version
FOR EACH ROW EXECUTE FUNCTION market.validate_rules_version_hash();

CREATE OR REPLACE FUNCTION market.validate_market_terms_hash()
RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE expected_hash text;
BEGIN
    expected_hash := encode(public.digest(convert_to(
        jsonb_build_object(
            'market_id', NEW.market_id,
            'valid_from_epoch_us', floor(extract(epoch from NEW.valid_from) * 1000000)::bigint,
            'tick_size', NEW.tick_size,
            'fee_rate', NEW.fee_rate,
            'fee_category', NEW.fee_category,
            'collateral_unit', NEW.collateral_unit,
            'contract_set', NEW.contract_set,
            'p_basis', NEW.p_basis
        )::text, 'UTF8'), 'sha256'), 'hex');
    IF lower(NEW.terms_hash) <> expected_hash THEN
        RAISE EXCEPTION 'terms_hash incorrect : SHA-256 du JSON canonique attendu';
    END IF;
    RETURN NEW;
END $$;
CREATE TRIGGER market_terms_hash_guard
BEFORE INSERT ON market.market_terms_version
FOR EACH ROW EXECUTE FUNCTION market.validate_market_terms_hash();

CREATE OR REPLACE FUNCTION market.validate_effective_rules()
RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE
    expected_ids bigint[];
    expected_text text;
    expected_hash text;
    n_ids integer;
    n_base integer;
BEGIN
    SELECT array_agg(rv.id ORDER BY
                     CASE WHEN rv.kind = 'additional_context' THEN 1 ELSE 0 END,
                     rv.priority, rv.valid_from, rv.id),
           string_agg('[' || rv.kind || '] ' || rv.rules_text_nfkc, E'\n\n' ORDER BY
                      CASE WHEN rv.kind = 'additional_context' THEN 1 ELSE 0 END,
                      rv.priority, rv.valid_from, rv.id)
      INTO expected_ids, expected_text
      FROM market.rules_version rv
     WHERE rv.market_id = NEW.market_id
       AND rv.valid_from <= NEW.as_of
       AND (rv.valid_to IS NULL OR NEW.as_of < rv.valid_to);

    IF expected_ids IS NULL OR cardinality(expected_ids) = 0 THEN
        RAISE EXCEPTION 'aucune règle effective active pour market_id=% as_of=%', NEW.market_id, NEW.as_of;
    END IF;
    SELECT count(*) INTO n_base
      FROM market.rules_version rv
     WHERE rv.market_id = NEW.market_id
       AND rv.kind IN ('original','amendment')
       AND rv.valid_from <= NEW.as_of
       AND (rv.valid_to IS NULL OR NEW.as_of < rv.valid_to);
    IF n_base <> 1 THEN
        RAISE EXCEPTION 'une et une seule version de base (original/amendment) doit être active : reçu %', n_base;
    END IF;
    SELECT count(*) INTO n_ids FROM unnest(expected_ids);
    IF n_ids <> cardinality(NEW.component_version_ids)
       OR expected_ids IS DISTINCT FROM NEW.component_version_ids THEN
        RAISE EXCEPTION 'component_version_ids ne correspond pas à l''ensemble ordonné des règles actives';
    END IF;
    IF expected_text IS DISTINCT FROM NEW.rules_text THEN
        RAISE EXCEPTION 'rules_text ne correspond pas à la concaténation canonique des versions actives';
    END IF;
    expected_hash := encode(public.digest(convert_to(NEW.rules_text, 'UTF8'), 'sha256'), 'hex');
    IF lower(NEW.rules_hash) <> expected_hash THEN
        RAISE EXCEPTION 'rules_hash incorrect : SHA-256 du texte effectif attendu';
    END IF;
    RETURN NEW;
END $$;

CREATE TRIGGER effective_rules_validate_insert
BEFORE INSERT ON market.effective_rules
FOR EACH ROW EXECUTE FUNCTION market.validate_effective_rules();

CREATE OR REPLACE FUNCTION market.guard_market_metadata_source()
RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE v_source_platform text;
BEGIN
    IF NEW.source_observation_id IS NOT NULL THEN
        SELECT platform INTO v_source_platform FROM market.source_observation
        WHERE id = NEW.source_observation_id;
        IF v_source_platform IS DISTINCT FROM NEW.platform THEN
            RAISE EXCEPTION 'market source_observation provient d''une autre plateforme';
        END IF;
    END IF;
    RETURN NEW;
END $$;
CREATE TRIGGER market_metadata_source_guard
BEFORE INSERT OR UPDATE ON market.market
FOR EACH ROW EXECUTE FUNCTION market.guard_market_metadata_source();

CREATE OR REPLACE FUNCTION market.guard_event_platform_source()
RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE v_source_platform text;
BEGIN
    IF NEW.source_observation_id IS NOT NULL THEN
        SELECT platform INTO v_source_platform FROM market.source_observation
        WHERE id = NEW.source_observation_id;
        IF v_source_platform IS DISTINCT FROM NEW.platform THEN
            RAISE EXCEPTION 'event_platform_ref source_observation provient d''une autre plateforme';
        END IF;
    END IF;
    IF NEW.exhaustiveness_snapshot_id IS NOT NULL THEN
        SELECT platform INTO v_source_platform FROM market.source_observation
        WHERE id = NEW.exhaustiveness_snapshot_id;
        IF v_source_platform IS DISTINCT FROM NEW.platform THEN
            RAISE EXCEPTION 'preuve d''exhaustivité issue d''une autre plateforme';
        END IF;
    END IF;
    RETURN NEW;
END $$;
CREATE TRIGGER event_platform_source_guard
BEFORE INSERT OR UPDATE ON market.event_platform_ref
FOR EACH ROW EXECUTE FUNCTION market.guard_event_platform_source();

CREATE TABLE market.quote_snapshot (
    id                    bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    market_id             bigint NOT NULL REFERENCES market.market,
    outcome_id            bigint NOT NULL REFERENCES market.outcome,
    source_observation_id bigint NOT NULL REFERENCES market.source_observation,
    observed_at           timestamptz NOT NULL,
    source_ts             timestamptz,
    bid                   numeric(18,10),
    ask                   numeric(18,10),
    mid                   numeric(18,10),
    last                  numeric(18,10),
    tick_size             numeric(18,10),
    quality               text NOT NULL CHECK (quality IN ('ok','stale','one_sided','empty','crossed')),
    CHECK (bid IS NULL OR bid BETWEEN 0 AND 1),
    CHECK (ask IS NULL OR ask BETWEEN 0 AND 1),
    CHECK (mid IS NULL OR mid BETWEEN 0 AND 1),
    CHECK (last IS NULL OR last BETWEEN 0 AND 1),
    CHECK (tick_size IS NULL OR tick_size > 0),
    -- v0.6 F-s05 : une cote inversée doit être étiquetée `crossed`, jamais `ok`.
    CONSTRAINT quote_snapshot_bid_le_ask CHECK (bid IS NULL OR ask IS NULL OR bid <= ask OR quality = 'crossed'),
    UNIQUE (outcome_id, observed_at),
    UNIQUE (id, market_id)
);

CREATE OR REPLACE FUNCTION market.validate_market_source_platform()
RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE v_market_platform text; v_source_platform text;
BEGIN
    IF TG_TABLE_NAME = 'quote_snapshot' THEN
        SELECT platform INTO v_market_platform FROM market.market WHERE id = NEW.market_id;
    ELSIF TG_TABLE_NAME = 'rules_version' OR TG_TABLE_NAME = 'market_terms_version' THEN
        SELECT m.platform INTO v_market_platform
        FROM market.market m WHERE m.id = NEW.market_id;
    END IF;

    IF TG_TABLE_NAME = 'quote_snapshot' THEN
        SELECT so.platform INTO v_source_platform
        FROM market.source_observation so WHERE so.id = NEW.source_observation_id;
        IF NOT EXISTS (SELECT 1 FROM market.outcome o
                       WHERE o.id = NEW.outcome_id AND o.market_id = NEW.market_id) THEN
            RAISE EXCEPTION 'quote_snapshot : outcome_id et market_id incohérents';
        END IF;
    ELSIF TG_TABLE_NAME = 'rules_version' THEN
        SELECT so.platform INTO v_source_platform
        FROM market.source_observation so WHERE so.id = NEW.snapshot_id;
    ELSIF TG_TABLE_NAME = 'market_terms_version' THEN
        SELECT so.platform INTO v_source_platform
        FROM market.source_observation so WHERE so.id = NEW.source_observation_id;
    END IF;
    IF v_market_platform IS DISTINCT FROM v_source_platform THEN
        RAISE EXCEPTION 'snapshot source sur une plateforme différente de la donnée normalisée';
    END IF;
    RETURN NEW;
END $$;

CREATE TRIGGER quote_source_platform_guard
BEFORE INSERT ON market.quote_snapshot
FOR EACH ROW EXECUTE FUNCTION market.validate_market_source_platform();
CREATE TRIGGER rules_source_platform_guard
BEFORE INSERT ON market.rules_version
FOR EACH ROW EXECUTE FUNCTION market.validate_market_source_platform();
CREATE TRIGGER terms_source_platform_guard
BEFORE INSERT ON market.market_terms_version
FOR EACH ROW EXECUTE FUNCTION market.validate_market_source_platform();

CREATE TABLE market.book_snapshot (
    outcome_id            bigint NOT NULL REFERENCES market.outcome,
    observed_at           timestamptz NOT NULL,
    source_observation_id bigint NOT NULL REFERENCES market.source_observation,
    source_ts             timestamptz,
    bids                  jsonb NOT NULL,
    asks                  jsonb NOT NULL,
    quality               text NOT NULL CHECK (quality IN ('ok','stale','one_sided','empty','crossed')),
    CONSTRAINT book_snapshot_levels_are_arrays CHECK (jsonb_typeof(bids) = 'array' AND jsonb_typeof(asks) = 'array'), -- v0.6 F-s06
    PRIMARY KEY (outcome_id, observed_at)
);

CREATE TABLE market.price_tick (
    outcome_id   bigint NOT NULL REFERENCES market.outcome,
    source_observation_id bigint NOT NULL REFERENCES market.source_observation,
    observed_at  timestamptz NOT NULL,
    source_ts    timestamptz,
    bid          numeric(18,10),
    ask          numeric(18,10),
    mid          numeric(18,10),
    last         numeric(18,10),
    quality      text NOT NULL CHECK (quality IN ('ok','stale','one_sided','empty','crossed')),
    CHECK (bid IS NULL OR bid BETWEEN 0 AND 1),
    CHECK (ask IS NULL OR ask BETWEEN 0 AND 1),
    CHECK (mid IS NULL OR mid BETWEEN 0 AND 1),
    CHECK (last IS NULL OR last BETWEEN 0 AND 1),
    CONSTRAINT price_tick_bid_le_ask CHECK (bid IS NULL OR ask IS NULL OR bid <= ask OR quality = 'crossed'), -- v0.6 F-s05
    PRIMARY KEY (outcome_id, observed_at)
);

-- Les observations de prix/carnet doivent référencer la même plateforme que l'issue.
CREATE OR REPLACE FUNCTION market.guard_outcome_source_platform()
RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE v_market_platform text; v_source_platform text;
BEGIN
    SELECT m.platform INTO v_market_platform
    FROM market.outcome o JOIN market.market m ON m.id = o.market_id
    WHERE o.id = NEW.outcome_id;
    SELECT platform INTO v_source_platform
    FROM market.source_observation WHERE id = NEW.source_observation_id;
    IF v_market_platform IS NULL OR v_market_platform IS DISTINCT FROM v_source_platform THEN
        RAISE EXCEPTION '% source sur une autre plateforme ou outcome inconnu', TG_TABLE_NAME;
    END IF;
    RETURN NEW;
END $$;
CREATE TRIGGER book_source_platform_guard
BEFORE INSERT ON market.book_snapshot
FOR EACH ROW EXECUTE FUNCTION market.guard_outcome_source_platform();
CREATE TRIGGER tick_source_platform_guard
BEFORE INSERT ON market.price_tick
FOR EACH ROW EXECUTE FUNCTION market.guard_outcome_source_platform();

-- Les payloads de marché et snapshots de prix sont append-only ; corrections = nouvelles observations.
CREATE TRIGGER outcome_append_only
BEFORE UPDATE OR DELETE ON market.outcome
FOR EACH ROW EXECUTE FUNCTION market.reject_append_only_mutation();
CREATE TRIGGER quote_snapshot_append_only
BEFORE UPDATE OR DELETE ON market.quote_snapshot
FOR EACH ROW EXECUTE FUNCTION market.reject_append_only_mutation();
CREATE TRIGGER book_snapshot_append_only
BEFORE UPDATE OR DELETE ON market.book_snapshot
FOR EACH ROW EXECUTE FUNCTION market.reject_append_only_mutation();
CREATE TRIGGER price_tick_append_only
BEFORE UPDATE OR DELETE ON market.price_tick
FOR EACH ROW EXECUTE FUNCTION market.reject_append_only_mutation();

-- ---------------------------------------------------------------------------
-- Contraintes logiques liées aux versions de règles
-- ---------------------------------------------------------------------------
CREATE TABLE market.logical_constraint (
    id                 bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    kind               text NOT NULL CHECK (kind IN
        ('implies','excludes','at_most_one','at_least_one','exactly_one')),
    status             text NOT NULL CHECK (status IN ('confirmed','unvalidated','invalidated')),
    evidence           text NOT NULL,
    reviewed_by        text,
    invalidation_reason text,
    created_at         timestamptz NOT NULL DEFAULT now(),
    CHECK (NULLIF(trim(evidence),'') IS NOT NULL),
    CHECK (status <> 'confirmed' OR NULLIF(trim(reviewed_by),'') IS NOT NULL),
    CHECK (status <> 'invalidated' OR NULLIF(trim(invalidation_reason),'') IS NOT NULL)
);

CREATE TABLE market.logical_constraint_member (
    constraint_id     bigint NOT NULL REFERENCES market.logical_constraint ON DELETE CASCADE,
    position_no       smallint NOT NULL CHECK (position_no >= 1),
    market_id         bigint NOT NULL REFERENCES market.market,
    rules_version_id  bigint NOT NULL,
    PRIMARY KEY (constraint_id, position_no),
    UNIQUE (constraint_id, market_id),
    FOREIGN KEY (rules_version_id, market_id) REFERENCES market.rules_version(id, market_id)
);

CREATE OR REPLACE FUNCTION market.validate_logical_constraint(p_id bigint)
RETURNS void LANGUAGE plpgsql AS $$
DECLARE
    v_kind text;
    v_status text;
    v_count integer;
    v_min_position integer;
    v_max_position integer;
    v_other_count integer;
    v_event_count integer;
    v_platform_count integer;
    v_event_id bigint;
    v_platform text;
    v_exhaustiveness text;
    v_event_market_count integer;
BEGIN
    SELECT kind, status INTO v_kind, v_status
    FROM market.logical_constraint WHERE id = p_id;
    IF NOT FOUND THEN RETURN; END IF;

    SELECT count(*), min(position_no), max(position_no)
      INTO v_count, v_min_position, v_max_position
    FROM market.logical_constraint_member WHERE constraint_id = p_id;
    IF v_count > 0 AND (v_min_position <> 1 OR v_max_position <> v_count) THEN
        RAISE EXCEPTION 'contrainte % : position_no doit être contigu de 1 à %', p_id, v_count;
    END IF;

    IF v_kind IN ('implies','excludes') AND v_count <> 2 THEN
        RAISE EXCEPTION 'contrainte % : % exige exactement 2 membres (reçu %)', p_id, v_kind, v_count;
    END IF;
    IF v_kind IN ('at_most_one','at_least_one','exactly_one') AND v_count < 1 THEN
        RAISE EXCEPTION 'contrainte % : groupe vide', p_id;
    END IF;

    IF v_kind = 'exactly_one' AND v_status = 'confirmed' THEN
        SELECT count(DISTINCT m.event_id), count(DISTINCT m.platform),
               min(m.event_id), min(m.platform)
        INTO v_event_count, v_platform_count, v_event_id, v_platform
        FROM market.logical_constraint_member lcm
        JOIN market.market m ON m.id = lcm.market_id
        WHERE lcm.constraint_id = p_id;
        IF v_event_count <> 1 OR v_platform_count <> 1 THEN
            RAISE EXCEPTION 'exactly_one % doit couvrir un seul événement et une seule plateforme', p_id;
        END IF;
        SELECT count(*) INTO v_event_market_count
          FROM market.market m
         WHERE m.event_id = v_event_id AND m.platform = v_platform;
        IF v_count <> v_event_market_count THEN
            RAISE EXCEPTION 'exactly_one % doit couvrir tous les marchés catalogués de l''événement/plateforme (membres %, marchés %)',
                p_id, v_count, v_event_market_count;
        END IF;
        SELECT exhaustiveness INTO v_exhaustiveness
        FROM market.event_platform_ref
        WHERE event_id = v_event_id AND platform = v_platform;
        IF v_exhaustiveness IS NULL OR v_exhaustiveness = 'unknown' THEN
            RAISE EXCEPTION 'exactly_one % non confirmable : exhaustivité du groupe inconnue', p_id;
        END IF;
        IF v_exhaustiveness = 'has_other' THEN
            SELECT count(*) INTO v_other_count
            FROM market.logical_constraint_member lcm
            JOIN market.market m ON m.id = lcm.market_id
            WHERE lcm.constraint_id = p_id AND m.is_other_outcome;
            IF v_other_count <> 1 THEN
                RAISE EXCEPTION 'exactly_one % déclaré has_other doit contenir exactement un membre is_other_outcome (reçu %)', p_id, v_other_count;
            END IF;
        END IF;
    END IF;
END $$;

CREATE OR REPLACE FUNCTION market.logical_constraint_row_guard()
RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF TG_OP = 'DELETE' THEN
        PERFORM market.validate_logical_constraint(OLD.id);
        RETURN OLD;
    END IF;
    PERFORM market.validate_logical_constraint(NEW.id);
    RETURN NEW;
END $$;

CREATE OR REPLACE FUNCTION market.logical_constraint_member_row_guard()
RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF TG_OP IN ('UPDATE','DELETE') THEN
        PERFORM market.validate_logical_constraint(OLD.constraint_id);
    END IF;
    IF TG_OP IN ('INSERT','UPDATE') THEN
        PERFORM market.validate_logical_constraint(NEW.constraint_id);
    END IF;
    RETURN NULL;
END $$;


CREATE TABLE market.logical_constraint_status_event (
    id              bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    constraint_id   bigint NOT NULL REFERENCES market.logical_constraint,
    old_status      text,
    new_status      text NOT NULL CHECK (new_status IN ('confirmed','unvalidated','invalidated')),
    reason          text,
    changed_by      text,
    changed_at      timestamptz NOT NULL DEFAULT now()
);

CREATE OR REPLACE FUNCTION market.audit_logical_constraint_status()
RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF TG_OP = 'INSERT' THEN
        INSERT INTO market.logical_constraint_status_event
            (constraint_id, old_status, new_status, reason, changed_by)
        VALUES (NEW.id, NULL, NEW.status, NEW.invalidation_reason, NEW.reviewed_by);
    ELSIF OLD.status IS DISTINCT FROM NEW.status THEN
        INSERT INTO market.logical_constraint_status_event
            (constraint_id, old_status, new_status, reason, changed_by)
        VALUES (NEW.id, OLD.status, NEW.status,
                COALESCE(NEW.invalidation_reason, NEW.evidence), NEW.reviewed_by);
    END IF;
    RETURN NEW;
END $$;
CREATE TRIGGER logical_constraint_status_audit
AFTER INSERT OR UPDATE OF status ON market.logical_constraint
FOR EACH ROW EXECUTE FUNCTION market.audit_logical_constraint_status();
CREATE TRIGGER logical_constraint_status_event_append_only
BEFORE UPDATE OR DELETE ON market.logical_constraint_status_event
FOR EACH ROW EXECUTE FUNCTION market.reject_append_only_mutation();

-- v0.6 F-s03 : le sens d'une contrainte confirmée (kind, evidence, relecteur) ne change pas sans repasser par
-- un autre statut. v0.5 laissait `UPDATE ... SET kind = ...` modifier une contrainte « confirmée » par un humain.
CREATE OR REPLACE FUNCTION market.guard_confirmed_constraint_meaning()
RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF OLD.status = 'confirmed' AND NEW.status = 'confirmed' AND
       (NEW.kind IS DISTINCT FROM OLD.kind OR NEW.evidence IS DISTINCT FROM OLD.evidence
        OR NEW.reviewed_by IS DISTINCT FROM OLD.reviewed_by) THEN
        RAISE EXCEPTION 'contrainte confirmée % : kind/evidence/reviewed_by immuables ; invalider puis revalider', OLD.id;
    END IF;
    RETURN NEW;
END $$;
CREATE TRIGGER logical_constraint_confirmed_meaning_guard
BEFORE UPDATE ON market.logical_constraint
FOR EACH ROW EXECUTE FUNCTION market.guard_confirmed_constraint_meaning();

CREATE CONSTRAINT TRIGGER logical_constraint_validate_deferred
AFTER INSERT OR UPDATE OR DELETE ON market.logical_constraint
DEFERRABLE INITIALLY DEFERRED FOR EACH ROW
EXECUTE FUNCTION market.logical_constraint_row_guard();

CREATE CONSTRAINT TRIGGER logical_constraint_member_validate_deferred
AFTER INSERT OR UPDATE OR DELETE ON market.logical_constraint_member
DEFERRABLE INITIALLY DEFERRED FOR EACH ROW
EXECUTE FUNCTION market.logical_constraint_member_row_guard();

CREATE OR REPLACE FUNCTION market.invalidate_constraint_on_member_change()
RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE v_old_id bigint; v_new_id bigint;
BEGIN
    IF TG_OP IN ('UPDATE','DELETE') THEN v_old_id := OLD.constraint_id; END IF;
    IF TG_OP IN ('INSERT','UPDATE') THEN v_new_id := NEW.constraint_id; END IF;
    IF v_old_id IS NOT NULL THEN
        UPDATE market.logical_constraint
           SET status = 'invalidated',
               invalidation_reason = 'Membres ou version de règles modifiés ; revue humaine requise.'
         WHERE id = v_old_id AND status = 'confirmed';
    END IF;
    IF v_new_id IS NOT NULL AND v_new_id IS DISTINCT FROM v_old_id THEN
        UPDATE market.logical_constraint
           SET status = 'invalidated',
               invalidation_reason = 'Membres ou version de règles modifiés ; revue humaine requise.'
         WHERE id = v_new_id AND status = 'confirmed';
    END IF;
    RETURN NULL;
END $$;
CREATE TRIGGER logical_constraint_member_invalidate
AFTER INSERT OR UPDATE OR DELETE ON market.logical_constraint_member
FOR EACH ROW EXECUTE FUNCTION market.invalidate_constraint_on_member_change();

CREATE OR REPLACE FUNCTION market.invalidate_constraints_for_new_rules()
RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    UPDATE market.logical_constraint lc
       SET status = 'invalidated',
           invalidation_reason = format('Nouvelle version de règles %s enregistrée pour market_id=%s ; revalidation humaine requise.', NEW.id, NEW.market_id)
     WHERE lc.status = 'confirmed'
       AND lc.id IN (
           SELECT DISTINCT lcm.constraint_id
             FROM market.logical_constraint_member lcm
            WHERE lcm.market_id = NEW.market_id
              AND lcm.rules_version_id <> NEW.id
       );
    RETURN NEW;
END $$;
CREATE TRIGGER rules_version_invalidate_constraints
AFTER INSERT ON market.rules_version
FOR EACH ROW EXECUTE FUNCTION market.invalidate_constraints_for_new_rules();

CREATE OR REPLACE FUNCTION market.event_exhaustiveness_guard()
RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE
    v_id bigint;
    v_event_id bigint;
    v_platform text;
BEGIN
    IF TG_OP IN ('UPDATE','DELETE') THEN
        FOR v_id IN
            SELECT DISTINCT lc.id
            FROM market.logical_constraint lc
            JOIN market.logical_constraint_member lcm ON lcm.constraint_id = lc.id
            JOIN market.market m ON m.id = lcm.market_id
            WHERE lc.kind = 'exactly_one' AND lc.status = 'confirmed'
              AND m.event_id = OLD.event_id AND m.platform = OLD.platform
        LOOP
            PERFORM market.validate_logical_constraint(v_id);
        END LOOP;
    END IF;
    IF TG_OP IN ('INSERT','UPDATE') THEN
        FOR v_id IN
            SELECT DISTINCT lc.id
            FROM market.logical_constraint lc
            JOIN market.logical_constraint_member lcm ON lcm.constraint_id = lc.id
            JOIN market.market m ON m.id = lcm.market_id
            WHERE lc.kind = 'exactly_one' AND lc.status = 'confirmed'
              AND m.event_id = NEW.event_id AND m.platform = NEW.platform
        LOOP
            PERFORM market.validate_logical_constraint(v_id);
        END LOOP;
    END IF;
    RETURN NULL;
END $$;

CREATE CONSTRAINT TRIGGER event_exhaustiveness_validate_deferred
AFTER UPDATE OF exhaustiveness, event_id, platform OR DELETE ON market.event_platform_ref
DEFERRABLE INITIALLY DEFERRED FOR EACH ROW
EXECUTE FUNCTION market.event_exhaustiveness_guard();

CREATE OR REPLACE FUNCTION market.market_exactly_one_membership_guard()
RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE v_id bigint;
BEGIN
    IF TG_OP IN ('UPDATE','DELETE') THEN
        FOR v_id IN
            SELECT DISTINCT lc.id
              FROM market.logical_constraint lc
              JOIN market.logical_constraint_member lcm ON lcm.constraint_id = lc.id
              JOIN market.market m ON m.id = lcm.market_id
             WHERE lc.kind = 'exactly_one' AND lc.status = 'confirmed'
               AND m.event_id = OLD.event_id AND m.platform = OLD.platform
        LOOP
            PERFORM market.validate_logical_constraint(v_id);
        END LOOP;
    END IF;
    IF TG_OP IN ('INSERT','UPDATE') THEN
        FOR v_id IN
            SELECT DISTINCT lc.id
              FROM market.logical_constraint lc
              JOIN market.logical_constraint_member lcm ON lcm.constraint_id = lc.id
              JOIN market.market m ON m.id = lcm.market_id
             WHERE lc.kind = 'exactly_one' AND lc.status = 'confirmed'
               AND m.event_id = NEW.event_id AND m.platform = NEW.platform
        LOOP
            PERFORM market.validate_logical_constraint(v_id);
        END LOOP;
    END IF;
    RETURN NULL;
END $$;
CREATE CONSTRAINT TRIGGER market_exactly_one_membership_validate_deferred
AFTER INSERT OR UPDATE OR DELETE ON market.market
DEFERRABLE INITIALLY DEFERRED FOR EACH ROW
EXECUTE FUNCTION market.market_exactly_one_membership_guard();

CREATE OR REPLACE FUNCTION market.validate_binary_market_outcomes()
RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE v_market_id bigint; v_n integer; v_min smallint; v_max smallint;
BEGIN
    IF TG_OP IN ('UPDATE','DELETE') THEN
        SELECT count(*), min(side), max(side) INTO v_n, v_min, v_max
        FROM market.outcome WHERE market_id = OLD.market_id;
        IF v_n <> 2 OR v_min <> -1 OR v_max <> 1 THEN
            RAISE EXCEPTION 'marché binaire % doit avoir exactement un outcome YES (+1) et NO (-1)', OLD.market_id;
        END IF;
    END IF;
    IF TG_OP IN ('INSERT','UPDATE') THEN
        SELECT count(*), min(side), max(side) INTO v_n, v_min, v_max
        FROM market.outcome WHERE market_id = NEW.market_id;
        IF v_n <> 2 OR v_min <> -1 OR v_max <> 1 THEN
            RAISE EXCEPTION 'marché binaire % doit avoir exactement un outcome YES (+1) et NO (-1)', NEW.market_id;
        END IF;
    END IF;
    RETURN NULL;
END $$;

CREATE CONSTRAINT TRIGGER binary_market_outcomes_deferred
AFTER INSERT OR UPDATE OR DELETE ON market.outcome
DEFERRABLE INITIALLY DEFERRED FOR EACH ROW
EXECUTE FUNCTION market.validate_binary_market_outcomes();

-- ---------------------------------------------------------------------------
-- Catalogue de risque commun aux plateformes
-- ---------------------------------------------------------------------------
CREATE TABLE market.platform_risk_snapshot (
    platform                text NOT NULL,
    contract_set            text NOT NULL,
    chain_id                bigint,
    collateral_unit         text NOT NULL,
    collateral_token        text,
    collateral_contract     text,
    collateral_price_source text,
    pause_or_freeze_notes   text,
    source_observation_id   bigint NOT NULL REFERENCES market.source_observation,
    observed_at             timestamptz NOT NULL,
    PRIMARY KEY (platform, contract_set, collateral_unit, observed_at)
);
CREATE TRIGGER platform_risk_snapshot_append_only
BEFORE UPDATE OR DELETE ON market.platform_risk_snapshot
FOR EACH ROW EXECUTE FUNCTION market.reject_append_only_mutation();
CREATE OR REPLACE FUNCTION market.guard_platform_risk_source()
RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE v_platform text;
BEGIN
    SELECT platform INTO v_platform FROM market.source_observation
    WHERE id = NEW.source_observation_id;
    IF v_platform IS DISTINCT FROM NEW.platform THEN
        RAISE EXCEPTION 'platform_risk_snapshot source sur une autre plateforme';
    END IF;
    RETURN NEW;
END $$;
CREATE TRIGGER platform_risk_source_guard
BEFORE INSERT ON market.platform_risk_snapshot
FOR EACH ROW EXECUTE FUNCTION market.guard_platform_risk_source();


-- ---------------------------------------------------------------------------
-- Historique immuable des règlements : ne jamais écraser un litige/révision
-- ---------------------------------------------------------------------------
CREATE TABLE market.settlement_event (
    id                    bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    outcome_id            bigint NOT NULL REFERENCES market.outcome,
    payout                numeric(18,10) NOT NULL CHECK (payout BETWEEN 0 AND 1),
    stage                 text NOT NULL CHECK (stage IN ('proposed','challenged','final','revised','voided')),
    effective_at          timestamptz NOT NULL,
    source_observation_id bigint NOT NULL REFERENCES market.source_observation,
    reason                text,
    UNIQUE (outcome_id, effective_at, stage)
);

CREATE OR REPLACE FUNCTION market.guard_settlement_source_platform()
RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE v_market_platform text; v_source_platform text;
BEGIN
    SELECT m.platform INTO v_market_platform
    FROM market.outcome o JOIN market.market m ON m.id = o.market_id
    WHERE o.id = NEW.outcome_id;
    SELECT platform INTO v_source_platform FROM market.source_observation
    WHERE id = NEW.source_observation_id;
    IF v_market_platform IS DISTINCT FROM v_source_platform THEN
        RAISE EXCEPTION 'settlement_event source sur une autre plateforme';
    END IF;
    RETURN NEW;
END $$;
CREATE TRIGGER settlement_source_platform_guard
BEFORE INSERT ON market.settlement_event
FOR EACH ROW EXECUTE FUNCTION market.guard_settlement_source_platform();

CREATE VIEW market.settlement_current AS
SELECT DISTINCT ON (se.outcome_id)
       se.outcome_id, se.payout, se.stage, se.effective_at, se.source_observation_id, se.reason
FROM market.settlement_event se
ORDER BY se.outcome_id, se.effective_at DESC, se.id DESC;

CREATE OR REPLACE FUNCTION market.check_complementary_settlement()
RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE
    v_outcome bigint;
    v_market bigint;
    v_side smallint;
    v_other_payout numeric;
    v_other_stage text;
    v_this_payout numeric;
    v_this_stage text;
BEGIN
    IF TG_OP = 'DELETE' THEN v_outcome := OLD.outcome_id; ELSE v_outcome := NEW.outcome_id; END IF;
    SELECT market_id, side INTO v_market, v_side FROM market.outcome WHERE id = v_outcome;
    IF NOT FOUND THEN RETURN NULL; END IF;

    SELECT payout, stage INTO v_this_payout, v_this_stage
    FROM market.settlement_current sc WHERE sc.outcome_id = v_outcome;
    SELECT sc.payout, sc.stage INTO v_other_payout, v_other_stage
    FROM market.settlement_current sc
    JOIN market.outcome o ON o.id = sc.outcome_id
    WHERE o.market_id = v_market AND o.side = -v_side;

    IF v_this_stage IN ('final','revised','voided') THEN
        -- NULL NOT IN (...) vaut NULL en SQL et ne déclenche pas IF : tester NULL explicitement.
        IF v_other_stage IS NULL OR v_other_stage NOT IN ('final','revised','voided') THEN
            RAISE EXCEPTION 'règlement terminal sans règlement complémentaire pour market_id=%', v_market;
        END IF;
    END IF;
    IF v_this_stage IN ('final','revised','voided') AND v_other_stage IN ('final','revised','voided')
       AND abs(v_this_payout + v_other_payout - 1.0) > 1e-8 THEN
        RAISE EXCEPTION 'règlement YES/NO non complémentaire pour market_id=% : % + %',
            v_market, v_this_payout, v_other_payout;
    END IF;
    RETURN NULL;
END $$;

CREATE TRIGGER settlement_event_append_only
BEFORE UPDATE OR DELETE ON market.settlement_event
FOR EACH ROW EXECUTE FUNCTION market.reject_append_only_mutation();

CREATE CONSTRAINT TRIGGER settlement_complementary_deferred
AFTER INSERT OR UPDATE OR DELETE ON market.settlement_event
DEFERRABLE INITIALLY DEFERRED FOR EACH ROW
EXECUTE FUNCTION market.check_complementary_settlement();

-- ---------------------------------------------------------------------------
-- Environnement de calcul, facteurs et blocs de dépendance
-- ---------------------------------------------------------------------------
CREATE TABLE market.compute_env (
    id                    bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    env_hash              text NOT NULL UNIQUE,
    code_commit           text NOT NULL,
    container_digest      text,
    dependency_lock_hash  text NOT NULL,
    python_version        text NOT NULL,
    numpy_version         text NOT NULL,
    scipy_version         text NOT NULL,
    highs_version         text,
    blas_lapack_info       jsonb NOT NULL,
    rng_algorithm         text NOT NULL
);
CREATE TRIGGER compute_env_append_only
BEFORE UPDATE OR DELETE ON market.compute_env
FOR EACH ROW EXECUTE FUNCTION market.reject_append_only_mutation();

CREATE TABLE market.dependence_block (
    id          bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    label       text NOT NULL,
    basis       text NOT NULL CHECK (basis IN ('logical','declared','temporal','manual')),
    reviewed_by text,
    created_at  timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE market.event_block (
    event_id bigint PRIMARY KEY REFERENCES market.event,
    block_id bigint NOT NULL REFERENCES market.dependence_block
);

-- ---------------------------------------------------------------------------
-- Données privées : chiffrement par sujet, rétention et suppression
-- ---------------------------------------------------------------------------
CREATE TABLE private.subject (
    id               uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    hmac_key_id      text NOT NULL,
    cipher_key_id    text NOT NULL,
    legal_basis      text,
    consent_at       timestamptz,
    retention_until  timestamptz NOT NULL,
    erased_at        timestamptz,
    key_destroyed_at timestamptz,
    erasure_reference text,
    created_at       timestamptz NOT NULL DEFAULT now(),
    CHECK (erased_at IS NULL OR erased_at >= created_at),
    CHECK ((erased_at IS NULL AND key_destroyed_at IS NULL AND erasure_reference IS NULL) OR
           (erased_at IS NOT NULL AND key_destroyed_at IS NOT NULL AND
            NULLIF(trim(erasure_reference),'') IS NOT NULL))
);

CREATE OR REPLACE FUNCTION private.guard_subject_delete()
RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF OLD.erased_at IS NULL OR OLD.key_destroyed_at IS NULL OR
       NULLIF(trim(OLD.erasure_reference),'') IS NULL THEN
        RAISE EXCEPTION 'suppression du sujet refusée : marquer l''effacement et la destruction vérifiée des clés avant DELETE';
    END IF;
    RETURN OLD;
END $$;
CREATE TRIGGER subject_delete_guard
BEFORE DELETE ON private.subject
FOR EACH ROW EXECUTE FUNCTION private.guard_subject_delete();

CREATE TABLE private.subject_wallet (
    subject_id       uuid NOT NULL REFERENCES private.subject ON DELETE CASCADE,
    address_hmac     bytea NOT NULL,
    address_cipher   bytea NOT NULL,
    key_id           text NOT NULL,
    wallet_type      text NOT NULL CHECK (wallet_type IN ('deposit','proxy','safe','eoa','unknown')),
    derivation       text NOT NULL CHECK (derivation IN ('siwe_signer','factory_computed','user_declared')),
    confidence       text NOT NULL CHECK (confidence IN ('verified','probable','declared')),
    verified_at      timestamptz,
    PRIMARY KEY (subject_id, address_hmac, key_id)
);

-- Les payloads de positions et paramètres de requête sont chiffrés sous une clé propre au sujet.
-- Le contenu chiffré ne doit pas être dupliqué dans les logs applicatifs.
CREATE TABLE private.personal_source_snapshot (
    id                 bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    subject_id         uuid NOT NULL REFERENCES private.subject ON DELETE CASCADE,
    platform           text NOT NULL,
    endpoint           text NOT NULL,
    api_version        text NOT NULL,
    content_hash       text NOT NULL CHECK (content_hash ~ '^[0-9a-f]{64}$'),
    payload_uri        text NOT NULL,
    payload_bytes      bigint NOT NULL CHECK (payload_bytes >= 0),
    payload_key_id     text NOT NULL,
    request_hash       text NOT NULL,
    request_params_cipher bytea NOT NULL,
    source_ts          timestamptz,
    observed_at        timestamptz NOT NULL
);

CREATE OR REPLACE FUNCTION private.guard_personal_source_key()
RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE v_key_id text; v_erased_at timestamptz;
BEGIN
    SELECT cipher_key_id, erased_at INTO v_key_id, v_erased_at
      FROM private.subject WHERE id = NEW.subject_id;
    IF NOT FOUND OR v_erased_at IS NOT NULL OR NEW.payload_key_id IS DISTINCT FROM v_key_id THEN
        RAISE EXCEPTION 'snapshot personnel : sujet absent/effacé ou clé de chiffrement incorrecte';
    END IF;
    RETURN NEW;
END $$;
CREATE TRIGGER personal_source_key_guard
BEFORE INSERT ON private.personal_source_snapshot
FOR EACH ROW EXECUTE FUNCTION private.guard_personal_source_key();

-- Les données privées sont append-only pendant leur durée de conservation.
-- La suppression n'est permise qu'après effacement/destruction de clé ou échéance.
CREATE OR REPLACE FUNCTION private.guard_personal_snapshot_mutation()
RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE v_erased_at timestamptz; v_retention_until timestamptz;
BEGIN
    IF TG_OP = 'UPDATE' THEN
        RAISE EXCEPTION 'snapshot personnel immuable : UPDATE interdit ; insérer une nouvelle observation';
    END IF;
    SELECT erased_at, retention_until INTO v_erased_at, v_retention_until
      FROM private.subject WHERE id = OLD.subject_id;
    IF NOT FOUND THEN
        -- Suppression en cascade après suppression autorisée du sujet.
        RETURN OLD;
    END IF;
    IF v_erased_at IS NULL AND v_retention_until > clock_timestamp() THEN
        RAISE EXCEPTION 'suppression refusée avant effacement du sujet ou échéance de rétention';
    END IF;
    RETURN OLD;
END $$;
CREATE TRIGGER personal_source_snapshot_retention_guard
BEFORE UPDATE OR DELETE ON private.personal_source_snapshot
FOR EACH ROW EXECUTE FUNCTION private.guard_personal_snapshot_mutation();
CREATE TRIGGER subject_wallet_retention_guard
BEFORE UPDATE OR DELETE ON private.subject_wallet
FOR EACH ROW EXECUTE FUNCTION private.guard_personal_snapshot_mutation();

CREATE TABLE private.position_snapshot (
    subject_id             uuid NOT NULL REFERENCES private.subject ON DELETE CASCADE,
    outcome_id             bigint NOT NULL REFERENCES market.outcome,
    observed_at            timestamptz NOT NULL,
    quantity               numeric(28,8) NOT NULL CHECK (quantity >= 0),
    cost_basis             numeric(28,8),
    fees_paid              numeric(28,8),
    source_snapshot_id     bigint REFERENCES private.personal_source_snapshot ON DELETE SET NULL,
    chain_block_number     bigint,
    chain_block_hash       text,
    quality                text NOT NULL DEFAULT 'ok'
        CHECK (quality IN ('ok','stale','partial','unavailable')),
    PRIMARY KEY (subject_id, outcome_id, observed_at)
);

CREATE TABLE market.combo (
    id                 bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    platform           text NOT NULL,
    platform_combo_id  text NOT NULL,
    definition_version integer NOT NULL DEFAULT 1 CHECK (definition_version > 0),
    observed_at        timestamptz NOT NULL,
    payoff_rule        text NOT NULL DEFAULT 'unknown'
        CHECK (payoff_rule IN ('all_or_nothing','product','unknown')),
    source_observation_id bigint REFERENCES market.source_observation,
    UNIQUE (platform, platform_combo_id, definition_version)
);

-- Une modification de contrat crée une nouvelle définition ; les positions
-- restent liées à la version observée au moment de leur snapshot.
CREATE TRIGGER combo_definition_append_only
BEFORE UPDATE OR DELETE ON market.combo
FOR EACH ROW EXECUTE FUNCTION market.reject_append_only_mutation();

CREATE TABLE market.combo_leg (
    combo_id    bigint NOT NULL REFERENCES market.combo ON DELETE CASCADE,
    outcome_id  bigint NOT NULL REFERENCES market.outcome,
    PRIMARY KEY (combo_id, outcome_id)
);
CREATE TRIGGER combo_leg_append_only
BEFORE UPDATE OR DELETE ON market.combo_leg
FOR EACH ROW EXECUTE FUNCTION market.reject_append_only_mutation();

-- v0.6 F-s04 : un combo ne mélange pas les plateformes et possède au moins 2 jambes (contrôle différé au COMMIT).
CREATE OR REPLACE FUNCTION market.guard_combo_leg_platform()
RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE v_combo_platform text; v_outcome_platform text;
BEGIN
    SELECT platform INTO v_combo_platform FROM market.combo WHERE id = NEW.combo_id;
    SELECT m.platform INTO v_outcome_platform
      FROM market.outcome o JOIN market.market m ON m.id = o.market_id WHERE o.id = NEW.outcome_id;
    IF v_combo_platform IS DISTINCT FROM v_outcome_platform THEN
        RAISE EXCEPTION 'combo_leg : issue d''une autre plateforme que le combo';
    END IF;
    RETURN NEW;
END $$;
CREATE TRIGGER combo_leg_platform_guard
BEFORE INSERT ON market.combo_leg
FOR EACH ROW EXECUTE FUNCTION market.guard_combo_leg_platform();

CREATE OR REPLACE FUNCTION market.check_combo_has_legs()
RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE v_n integer;
BEGIN
    SELECT count(*) INTO v_n FROM market.combo_leg WHERE combo_id = NEW.id;
    IF v_n < 2 THEN
        RAISE EXCEPTION 'combo % : au moins 2 jambes requises (reçu %) ; une modification crée une nouvelle définition', NEW.id, v_n;
    END IF;
    RETURN NULL;
END $$;
CREATE CONSTRAINT TRIGGER combo_has_legs_deferred
AFTER INSERT ON market.combo
DEFERRABLE INITIALLY DEFERRED FOR EACH ROW
EXECUTE FUNCTION market.check_combo_has_legs();

CREATE TABLE private.combo_position_snapshot (
    subject_id             uuid NOT NULL REFERENCES private.subject ON DELETE CASCADE,
    combo_id               bigint NOT NULL REFERENCES market.combo,
    observed_at            timestamptz NOT NULL,
    quantity               numeric(28,8) NOT NULL CHECK (quantity >= 0),
    cost_basis             numeric(28,8),
    fees_paid              numeric(28,8),
    source_snapshot_id     bigint REFERENCES private.personal_source_snapshot ON DELETE SET NULL,
    PRIMARY KEY (subject_id, combo_id, observed_at)
);

CREATE TABLE private.platform_exposure_snapshot (
    subject_id             uuid NOT NULL REFERENCES private.subject ON DELETE CASCADE,
    platform               text NOT NULL,
    contract_set           text NOT NULL,
    collateral_unit        text NOT NULL,
    available_collateral   numeric(28,8) NOT NULL DEFAULT 0 CHECK (available_collateral >= 0),
    locked_collateral      numeric(28,8) NOT NULL DEFAULT 0 CHECK (locked_collateral >= 0),
    unsettled_collateral   numeric(28,8) NOT NULL DEFAULT 0 CHECK (unsettled_collateral >= 0),
    collateral_price_usd  numeric(28,8) CHECK (collateral_price_usd IS NULL OR collateral_price_usd >= 0),
    observed_at            timestamptz NOT NULL,
    source_snapshot_id     bigint REFERENCES private.personal_source_snapshot ON DELETE SET NULL,
    quality                text NOT NULL CHECK (quality IN ('ok','stale','partial','unavailable')),
    PRIMARY KEY (subject_id, platform, contract_set, collateral_unit, observed_at)
);

CREATE TRIGGER position_snapshot_retention_guard
BEFORE UPDATE OR DELETE ON private.position_snapshot
FOR EACH ROW EXECUTE FUNCTION private.guard_personal_snapshot_mutation();
CREATE TRIGGER combo_position_snapshot_retention_guard
BEFORE UPDATE OR DELETE ON private.combo_position_snapshot
FOR EACH ROW EXECUTE FUNCTION private.guard_personal_snapshot_mutation();
CREATE TRIGGER platform_exposure_retention_guard
BEFORE UPDATE OR DELETE ON private.platform_exposure_snapshot
FOR EACH ROW EXECUTE FUNCTION private.guard_personal_snapshot_mutation();

CREATE TABLE private.risk_report (
    id               uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    subject_id       uuid REFERENCES private.subject ON DELETE CASCADE,
    as_of            timestamptz NOT NULL,
    horizon          text NOT NULL,
    formula_version  text NOT NULL,
    input_hash       text NOT NULL,
    quality_status   text NOT NULL CHECK (quality_status IN ('validated','unvalidated','unavailable')),
    results          jsonb NOT NULL,
    created_at       timestamptz NOT NULL DEFAULT now()
);

CREATE UNIQUE INDEX risk_report_dedup
ON private.risk_report (subject_id, as_of, formula_version, input_hash) NULLS NOT DISTINCT;

CREATE TABLE private.risk_report_provenance (
    report_id               uuid PRIMARY KEY REFERENCES private.risk_report ON DELETE CASCADE,
    env_id                  bigint NOT NULL REFERENCES market.compute_env,
    normalized_input_hash   text NOT NULL,
    draw_count              bigint CHECK (draw_count IS NULL OR draw_count >= 0),
    rng_seed                bytea,
    horizon                 text NOT NULL,
    tolerance_regime        text NOT NULL,
    review_status           text NOT NULL CHECK (review_status IN ('reviewed','unreviewed','not_applicable')),
    reviewed_by             text,
    data_snapshot_manifest  jsonb NOT NULL DEFAULT '[]'::jsonb
);

CREATE OR REPLACE FUNCTION private.guard_risk_report_mutation()
RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE v_erased_at timestamptz; v_retention_until timestamptz;
BEGIN
    IF TG_OP = 'UPDATE' THEN
        RAISE EXCEPTION 'risk_report immuable : publier un nouveau rapport versionné';
    END IF;
    IF OLD.subject_id IS NULL THEN
        RETURN OLD; -- rapport hypothétique sans sujet lié
    END IF;
    SELECT erased_at, retention_until INTO v_erased_at, v_retention_until
      FROM private.subject WHERE id = OLD.subject_id;
    IF NOT FOUND THEN RETURN OLD; END IF; -- suppression en cascade après effacement autorisé
    IF v_erased_at IS NULL AND v_retention_until > clock_timestamp() THEN
        RAISE EXCEPTION 'rapport lié à un sujet : suppression refusée avant effacement ou échéance';
    END IF;
    RETURN OLD;
END $$;
CREATE TRIGGER risk_report_retention_guard
BEFORE UPDATE OR DELETE ON private.risk_report
FOR EACH ROW EXECUTE FUNCTION private.guard_risk_report_mutation();

CREATE TABLE private.report_input (
    report_id  uuid NOT NULL REFERENCES private.risk_report ON DELETE CASCADE,
    kind       text NOT NULL CHECK (kind IN
        ('market_snapshot','market_terms_version','rules_version','position_snapshot','book_snapshot','settlement_event','platform_exposure')),
    ref_id     text NOT NULL,
    PRIMARY KEY (report_id, kind, ref_id)
);

CREATE OR REPLACE FUNCTION private.guard_report_child_mutation()
RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE v_subject_id uuid; v_erased_at timestamptz; v_retention_until timestamptz;
BEGIN
    IF TG_OP = 'UPDATE' THEN
        RAISE EXCEPTION 'provenance de rapport immuable';
    END IF;
    SELECT subject_id INTO v_subject_id FROM private.risk_report WHERE id = OLD.report_id;
    IF NOT FOUND OR v_subject_id IS NULL THEN RETURN OLD; END IF;
    SELECT erased_at, retention_until INTO v_erased_at, v_retention_until
      FROM private.subject WHERE id = v_subject_id;
    IF NOT FOUND THEN RETURN OLD; END IF;
    IF v_erased_at IS NULL AND v_retention_until > clock_timestamp() THEN
        RAISE EXCEPTION 'provenance liée à un sujet : suppression refusée avant effacement ou échéance';
    END IF;
    RETURN OLD;
END $$;
CREATE TRIGGER report_input_retention_guard
BEFORE UPDATE OR DELETE ON private.report_input
FOR EACH ROW EXECUTE FUNCTION private.guard_report_child_mutation();
CREATE TRIGGER report_provenance_retention_guard
BEFORE UPDATE OR DELETE ON private.risk_report_provenance
FOR EACH ROW EXECUTE FUNCTION private.guard_report_child_mutation();

-- ---------------------------------------------------------------------------
-- Prévisions assignées : non-réponses observées, ancrage externe, lot fermé
-- ---------------------------------------------------------------------------
CREATE TABLE private.forecaster (
    id             uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    subject_id     uuid REFERENCES private.subject ON DELETE SET NULL,
    handle_hmac    bytea,
    handle_hmac_key_id text,
    handle_cipher  bytea,
    cipher_key_id  text,
    created_at     timestamptz NOT NULL DEFAULT now(),
    verified_at    timestamptz,
    CHECK ((handle_cipher IS NULL AND cipher_key_id IS NULL) OR
           (handle_cipher IS NOT NULL AND cipher_key_id IS NOT NULL)),
    CHECK ((handle_hmac IS NULL AND handle_hmac_key_id IS NULL) OR
           (handle_hmac IS NOT NULL AND handle_hmac_key_id IS NOT NULL))
);
CREATE UNIQUE INDEX forecaster_handle_hmac_uq
ON private.forecaster (handle_hmac) WHERE handle_hmac IS NOT NULL;

CREATE OR REPLACE FUNCTION private.guard_forecaster_identity_key()
RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE v_cipher_key text; v_hmac_key text; v_erased_at timestamptz;
BEGIN
    IF TG_OP = 'UPDATE' AND NEW.subject_id IS NULL AND OLD.subject_id IS NOT NULL THEN
        -- Suppression du sujet : les clés correspondantes sont détruites hors base (KMS/HSM).
        RETURN NEW;
    END IF;
    SELECT cipher_key_id, hmac_key_id, erased_at
      INTO v_cipher_key, v_hmac_key, v_erased_at
      FROM private.subject WHERE id = NEW.subject_id;
    IF NOT FOUND OR v_erased_at IS NOT NULL
       OR NEW.cipher_key_id IS DISTINCT FROM v_cipher_key
       OR NEW.handle_hmac_key_id IS DISTINCT FROM v_hmac_key THEN
        RAISE EXCEPTION 'identité forecaster : sujet absent/effacé ou clés non liées au sujet';
    END IF;
    RETURN NEW;
END $$;
CREATE TRIGGER forecaster_identity_key_guard
BEFORE INSERT OR UPDATE OF subject_id, cipher_key_id, handle_hmac_key_id ON private.forecaster
FOR EACH ROW EXECUTE FUNCTION private.guard_forecaster_identity_key();

CREATE OR REPLACE FUNCTION private.guard_forecaster_retention()
RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE v_erased_at timestamptz; v_key_destroyed_at timestamptz; v_retention_until timestamptz;
BEGIN
    IF TG_OP = 'UPDATE' THEN
        IF NEW.subject_id IS NULL AND OLD.subject_id IS NOT NULL THEN
            SELECT erased_at, key_destroyed_at, retention_until
              INTO v_erased_at, v_key_destroyed_at, v_retention_until
              FROM private.subject WHERE id = OLD.subject_id;
            -- v0.6 F-s07 : l'action FK `ON DELETE SET NULL` s'exécute quand le sujet est DÉJÀ supprimé (NOT FOUND) :
            -- la suppression a alors été autorisée par private.guard_subject_delete. v0.5 levait l'exception.
            IF NOT FOUND THEN
                RETURN NEW;
            END IF;
            IF v_erased_at IS NULL OR v_key_destroyed_at IS NULL THEN
                RAISE EXCEPTION 'forecaster : dissociation permise uniquement après effacement et destruction des clés';
            END IF;
            RETURN NEW;
        END IF;
        RAISE EXCEPTION 'identité forecaster immuable hors dissociation après effacement';
    END IF;
    SELECT erased_at, key_destroyed_at, retention_until
      INTO v_erased_at, v_key_destroyed_at, v_retention_until
      FROM private.subject WHERE id = OLD.subject_id;
    IF FOUND AND v_erased_at IS NULL AND v_retention_until > clock_timestamp() THEN
        RAISE EXCEPTION 'forecaster lié à un sujet : suppression refusée avant effacement ou échéance';
    END IF;
    RETURN OLD;
END $$;
CREATE TRIGGER forecaster_identity_retention_guard
BEFORE UPDATE OR DELETE ON private.forecaster
FOR EACH ROW EXECUTE FUNCTION private.guard_forecaster_retention();

CREATE TABLE private.forecast_batch (
    id          uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    closes_at   timestamptz NOT NULL,
    closed_at   timestamptz,
    revealed_at timestamptz,
    state       text NOT NULL DEFAULT 'open'
        CHECK (state IN ('open','closed','revealed','scored')),
    created_at  timestamptz NOT NULL DEFAULT now(),
    CHECK (closes_at > created_at),
    CHECK (closed_at IS NULL OR closed_at >= created_at),
    CHECK (revealed_at IS NULL OR (closed_at IS NOT NULL AND revealed_at >= closed_at))
);

CREATE OR REPLACE FUNCTION private.guard_forecast_batch_insert()
RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    NEW.created_at := clock_timestamp();
    IF NEW.state IS DISTINCT FROM 'open' OR NEW.closed_at IS NOT NULL OR NEW.revealed_at IS NOT NULL
       OR NEW.closes_at <= NEW.created_at THEN
        RAISE EXCEPTION 'un lot doit être créé ouvert, non fermé et avec une échéance future';
    END IF;
    RETURN NEW;
END $$;
CREATE TRIGGER forecast_batch_insert_guard
BEFORE INSERT ON private.forecast_batch
FOR EACH ROW EXECUTE FUNCTION private.guard_forecast_batch_insert();

CREATE TABLE private.forecast_assignment (
    batch_id          uuid NOT NULL REFERENCES private.forecast_batch ON DELETE CASCADE,
    forecaster_id     uuid NOT NULL REFERENCES private.forecaster,
    market_id         bigint NOT NULL REFERENCES market.market,
    assigned_at       timestamptz NOT NULL DEFAULT clock_timestamp(),
    responded         boolean NOT NULL DEFAULT false,
    responded_at      timestamptz,
    nonresponse_code text CHECK (nonresponse_code IS NULL OR nonresponse_code IN
        ('declined','unavailable','technical_failure','not_observed','other_controlled')),
    PRIMARY KEY (batch_id, forecaster_id, market_id),
    CHECK (responded = (responded_at IS NOT NULL)),
    CONSTRAINT forecast_assignment_responded_no_nonresponse
        CHECK (NOT responded OR nonresponse_code IS NULL)
);

CREATE OR REPLACE FUNCTION private.guard_forecast_assignment_insert()
RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE v_state text; v_closes_at timestamptz;
BEGIN
    NEW.assigned_at := clock_timestamp();
    -- Une assignation ne vaut jamais réponse : seul le trigger AFTER INSERT de forecast
    -- peut passer responded=true et fixer responded_at après une prévision scellée.
    NEW.responded := false;
    NEW.responded_at := NULL;
    SELECT state, closes_at INTO v_state, v_closes_at
    FROM private.forecast_batch WHERE id = NEW.batch_id FOR UPDATE;
    IF NOT FOUND OR v_state <> 'open' OR NEW.assigned_at > v_closes_at THEN
        RAISE EXCEPTION 'assignation impossible : lot fermé, inconnu ou hors délai';
    END IF;
    RETURN NEW;
END $$;
CREATE TRIGGER forecast_assignment_insert_guard
BEFORE INSERT ON private.forecast_assignment
FOR EACH ROW EXECUTE FUNCTION private.guard_forecast_assignment_insert();

-- Le service d'ancrage calcule une feuille canonique par assignation :
-- receipt_hash si responded=true ; sinon batch_id|forecaster_id|market_id|assigned_at|nonresponse_code.
-- L'application doit vérifier la racine avec tree_version et publier le manifeste de feuilles.
CREATE TABLE private.batch_anchor (
    batch_id    uuid PRIMARY KEY REFERENCES private.forecast_batch ON DELETE CASCADE,
    merkle_root text NOT NULL CHECK (merkle_root ~ '^[0-9a-fA-F]{64}$'),
    hash_algorithm text NOT NULL DEFAULT 'sha256' CHECK (hash_algorithm = 'sha256'),
    leaf_count  bigint NOT NULL CHECK (leaf_count > 0),
    tree_version text NOT NULL,
    provider    text NOT NULL,
    anchor_ref  text NOT NULL,
    anchored_at timestamptz NOT NULL
);

CREATE TABLE private.forecast (
    id                    bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    batch_id              uuid NOT NULL,
    forecaster_id         uuid NOT NULL,
    market_id             bigint NOT NULL,
    p                     numeric(12,10) NOT NULL CHECK (p > 0 AND p < 1),
    p_market              numeric(12,10) NOT NULL CHECK (p_market > 0 AND p_market < 1),
    p_market_snapshot_id  bigint NOT NULL,
    thesis_cipher         bytea NOT NULL,
    falsifiers_cipher     bytea NOT NULL,
    payload_key_id        text NOT NULL, -- clé dédiée au sujet ; détruite lors de l'effacement validé
    submitted_at          timestamptz NOT NULL DEFAULT clock_timestamp(),
    receipt_hash          text NOT NULL UNIQUE CHECK (receipt_hash ~ '^[0-9a-f]{64}$'),
    supersedes            bigint REFERENCES private.forecast,
    UNIQUE (batch_id, forecaster_id, market_id),
    FOREIGN KEY (batch_id, forecaster_id, market_id)
        REFERENCES private.forecast_assignment(batch_id, forecaster_id, market_id),
    FOREIGN KEY (p_market_snapshot_id, market_id)
        REFERENCES market.quote_snapshot(id, market_id)
);

COMMENT ON COLUMN private.forecast.receipt_hash IS
'Empreinte SHA-256 recalculée par trigger à partir du contenu canonique et de l''horodatage serveur.';

CREATE TABLE private.forecast_score (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    forecast_id bigint NOT NULL REFERENCES private.forecast,
    settlement_event_id bigint NOT NULL REFERENCES market.settlement_event,
    block_id bigint REFERENCES market.dependence_block,
    outcome_value numeric(18,10) NOT NULL CHECK (outcome_value BETWEEN 0 AND 1),
    scoring_eligible boolean NOT NULL,
    exclusion_reason text,
    brier numeric(18,10) CHECK (brier IS NULL OR brier >= 0),
    log_loss numeric(28,12) CHECK (log_loss IS NULL OR log_loss >= 0),
    market_brier numeric(18,10) CHECK (market_brier IS NULL OR market_brier >= 0),
    scoring_version text NOT NULL,
    scored_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    UNIQUE (forecast_id, settlement_event_id, scoring_version),
    CHECK (NOT scoring_eligible OR outcome_value IN (0,1)),
    CHECK ((scoring_eligible AND brier IS NOT NULL AND log_loss IS NOT NULL AND exclusion_reason IS NULL) OR
           (NOT scoring_eligible AND brier IS NULL AND log_loss IS NULL AND NULLIF(trim(exclusion_reason),'') IS NOT NULL))
);

CREATE TABLE private.forecaster_score_history (
    forecaster_id uuid NOT NULL REFERENCES private.forecaster,
    as_of timestamptz NOT NULL,
    n_resolved integer NOT NULL CHECK (n_resolved >= 0),
    n_blocks integer NOT NULL CHECK (n_blocks >= 0),
    brier numeric(18,10),
    log_loss numeric(28,12),
    bss numeric(18,10),
    bss_ci_low numeric(18,10),
    bss_ci_high numeric(18,10),
    scoring_version text NOT NULL,
    PRIMARY KEY (forecaster_id, as_of, scoring_version),
    CHECK (bss_ci_low IS NULL OR bss_ci_high IS NULL OR bss_ci_low <= bss_ci_high)
);

CREATE OR REPLACE FUNCTION private.validate_forecast_score()
RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE v_p numeric; v_pm numeric; v_market_id bigint; v_payout numeric;
        v_stage text; v_outcome_market_id bigint; v_eps numeric := 1e-12; v_side smallint;
        expected_brier numeric; expected_market_brier numeric; expected_log_loss numeric;
BEGIN
    SELECT f.p, f.p_market, f.market_id INTO v_p, v_pm, v_market_id
    FROM private.forecast f WHERE f.id = NEW.forecast_id;
    SELECT se.payout, se.stage, o.market_id, o.side INTO v_payout, v_stage, v_outcome_market_id, v_side
    FROM market.settlement_event se
    JOIN market.outcome o ON o.id = se.outcome_id
    WHERE se.id = NEW.settlement_event_id;
    IF NOT FOUND OR v_outcome_market_id <> v_market_id OR v_stage NOT IN ('final','revised') THEN
        RAISE EXCEPTION 'score lié à une résolution absente, non finale ou à un autre marché';
    END IF;
    -- v0.6 F-s08 : p est P(YES). Un règlement du token NO (payout complémentaire) inverserait le score.
    IF v_side <> 1 THEN
        RAISE EXCEPTION 'score : le règlement doit être celui du token YES (p est la probabilité de YES)';
    END IF;
    IF NEW.outcome_value IS DISTINCT FROM v_payout THEN
        RAISE EXCEPTION 'outcome_value diffère du payout de règlement enregistré';
    END IF;
    IF NEW.scoring_eligible THEN
        IF v_payout NOT IN (0,1) THEN
            RAISE EXCEPTION 'un règlement fractionnaire ne peut pas être scoré comme issue binaire';
        END IF;
        expected_brier := power(v_p - v_payout, 2);
        expected_market_brier := power(v_pm - v_payout, 2);
        expected_log_loss := -(v_payout * ln(greatest(v_p, v_eps)) +
                               (1 - v_payout) * ln(greatest(1 - v_p, v_eps)));
        IF abs(NEW.brier - expected_brier) > 1e-8 OR
           NEW.market_brier IS NULL OR abs(NEW.market_brier - expected_market_brier) > 1e-8 OR
           abs(NEW.log_loss - expected_log_loss) > 1e-8 THEN
            RAISE EXCEPTION 'métriques Brier/log-loss incompatibles avec la prévision et la résolution';
        END IF;
    ELSIF NEW.exclusion_reason IS NULL OR trim(NEW.exclusion_reason) = '' THEN
        RAISE EXCEPTION 'raison d''exclusion obligatoire';
    END IF;
    RETURN NEW;
END $$;
CREATE TRIGGER forecast_score_validation
BEFORE INSERT ON private.forecast_score
FOR EACH ROW EXECUTE FUNCTION private.validate_forecast_score();

CREATE TRIGGER forecast_score_append_only
BEFORE UPDATE OR DELETE ON private.forecast_score
FOR EACH ROW EXECUTE FUNCTION market.reject_append_only_mutation();
CREATE TRIGGER forecaster_score_history_append_only
BEFORE UPDATE OR DELETE ON private.forecaster_score_history
FOR EACH ROW EXECUTE FUNCTION market.reject_append_only_mutation();

CREATE OR REPLACE FUNCTION private.guard_forecast_insert()
RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE
    v_state text;
    v_closes_at timestamptz;
    v_created_at timestamptz;
    v_assigned_at timestamptz;
    v_responded boolean;
    v_cipher_key_id text;
    v_quote_market_id bigint;
    v_quote_observed_at timestamptz;
    v_quote_quality text;
    v_quote_bid numeric;
    v_quote_ask numeric;
    v_quote_mid numeric;
    v_quote_last numeric;
    v_p_basis text;
    v_expected_p_market numeric;
    v_terms_version_id bigint;
    v_terms_hash text;
    v_effective_rules_id bigint;
    v_effective_rules_hash text;
    v_assignment_at timestamptz;
    v_receipt_payload jsonb;
BEGIN
    -- L'horodatage est attribué côté serveur : un client ne peut pas antidater un avis.
    NEW.submitted_at := clock_timestamp();
    SELECT state, closes_at, created_at INTO v_state, v_closes_at, v_created_at
    FROM private.forecast_batch WHERE id = NEW.batch_id FOR UPDATE;
    IF NOT FOUND OR v_state <> 'open' OR NEW.submitted_at > v_closes_at THEN
        RAISE EXCEPTION 'lot fermé, inconnu ou hors délai : nouvelle prévision refusée';
    END IF;
    SELECT responded, assigned_at INTO v_responded, v_assigned_at
    FROM private.forecast_assignment
    WHERE batch_id = NEW.batch_id AND forecaster_id = NEW.forecaster_id
      AND market_id = NEW.market_id FOR UPDATE;
    IF NOT FOUND OR v_responded OR NEW.submitted_at < v_assigned_at OR NEW.submitted_at < v_created_at THEN
        RAISE EXCEPTION 'assignation absente, déjà répondue ou horodatage invalide';
    END IF;
    SELECT s.cipher_key_id INTO v_cipher_key_id
    FROM private.forecaster f
    JOIN private.subject s ON s.id = f.subject_id
    WHERE f.id = NEW.forecaster_id AND s.erased_at IS NULL;
    IF NOT FOUND OR NEW.payload_key_id IS DISTINCT FROM v_cipher_key_id THEN
        RAISE EXCEPTION 'clé de chiffrement absente, sujet effacé ou clé payload non liée au sujet';
    END IF;
    SELECT market_id, observed_at, quality, bid, ask, mid, last
      INTO v_quote_market_id, v_quote_observed_at, v_quote_quality,
           v_quote_bid, v_quote_ask, v_quote_mid, v_quote_last
      FROM market.quote_snapshot WHERE id = NEW.p_market_snapshot_id;
    IF NOT FOUND OR v_quote_market_id <> NEW.market_id OR
       v_quote_observed_at > NEW.submitted_at OR v_quote_quality <> 'ok' THEN
        RAISE EXCEPTION 'snapshot de prix de marché absent, futur, non fiable ou rattaché à un autre marché';
    END IF;
    -- v0.6 F-s09 : p est P(YES) ; p_market doit venir d'une cote du token YES, jamais du token NO.
    IF NOT EXISTS (SELECT 1 FROM market.quote_snapshot q JOIN market.outcome o ON o.id = q.outcome_id
                   WHERE q.id = NEW.p_market_snapshot_id AND o.side = 1) THEN
        RAISE EXCEPTION 'p_market doit provenir d''une cote du token YES (side=+1)';
    END IF;
    -- v0.6 F-s10 : une révision remplace une prévision antérieure du même forecaster, sur le même marché, d'un autre lot.
    IF NEW.supersedes IS NOT NULL AND NOT EXISTS (
        SELECT 1 FROM private.forecast f0
         WHERE f0.id = NEW.supersedes AND f0.forecaster_id = NEW.forecaster_id
           AND f0.market_id = NEW.market_id AND f0.batch_id <> NEW.batch_id
           AND f0.submitted_at < NEW.submitted_at) THEN
        RAISE EXCEPTION 'supersedes doit référencer une prévision antérieure du même forecaster sur le même marché, dans un autre lot';
    END IF;
    SELECT mt.id, mt.terms_hash, mt.p_basis
      INTO v_terms_version_id, v_terms_hash, v_p_basis
      FROM market.market_terms_version mt
     WHERE mt.market_id = NEW.market_id
       AND mt.valid_from <= v_quote_observed_at
       AND (mt.valid_to IS NULL OR v_quote_observed_at < mt.valid_to);
    IF NOT FOUND OR v_p_basis IS NULL OR v_p_basis = 'user' THEN
        RAISE EXCEPTION 'base de prix marché absente ou non exploitable pour le scoring';
    END IF;
    v_expected_p_market := CASE v_p_basis
        WHEN 'bid' THEN v_quote_bid
        WHEN 'ask' THEN v_quote_ask
        WHEN 'mid' THEN v_quote_mid
        WHEN 'last' THEN v_quote_last
        ELSE NULL
    END;
    IF v_expected_p_market IS NULL OR abs(v_expected_p_market - NEW.p_market) > 1e-8 THEN
        RAISE EXCEPTION 'p_market ne correspond pas à la quote snapshot et à p_basis=%', v_p_basis;
    END IF;
    SELECT id, rules_hash INTO v_effective_rules_id, v_effective_rules_hash
      FROM market.effective_rules
     WHERE market_id = NEW.market_id AND as_of <= NEW.submitted_at
     ORDER BY as_of DESC LIMIT 1;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'règles effectives absentes à la date de soumission';
    END IF;
    SELECT assigned_at INTO v_assignment_at
      FROM private.forecast_assignment
     WHERE batch_id = NEW.batch_id AND forecaster_id = NEW.forecaster_id
       AND market_id = NEW.market_id;

    -- Hash calculé côté base : le client ne choisit ni la date, ni le reçu.
    -- Les contenus privés ne sont pas inclus en clair, uniquement leurs empreintes.
    v_receipt_payload := jsonb_build_object(
        'forecast_id', NEW.id,
        'batch_id', NEW.batch_id,
        'forecaster_id', NEW.forecaster_id,
        'market_id', NEW.market_id,
        'assigned_at_epoch_us', floor(extract(epoch FROM v_assignment_at) * 1000000)::bigint,
        'effective_rules_id', v_effective_rules_id,
        'effective_rules_hash', v_effective_rules_hash,
        'market_terms_version_id', v_terms_version_id,
        'market_terms_hash', v_terms_hash,
        'p_basis', v_p_basis,
        'p', NEW.p,
        'p_market', NEW.p_market,
        'p_market_snapshot_id', NEW.p_market_snapshot_id,
        'thesis_cipher_sha256', encode(public.digest(NEW.thesis_cipher, 'sha256'), 'hex'),
        'falsifiers_cipher_sha256', encode(public.digest(NEW.falsifiers_cipher, 'sha256'), 'hex'),
        'payload_key_id', NEW.payload_key_id,
        'submitted_at_epoch_us', floor(extract(epoch FROM NEW.submitted_at) * 1000000)::bigint,
        'supersedes', NEW.supersedes
    );
    NEW.receipt_hash := encode(public.digest(convert_to(v_receipt_payload::text, 'UTF8'), 'sha256'), 'hex');
    RETURN NEW;
END $$;

CREATE TRIGGER forecast_insert_guard
BEFORE INSERT ON private.forecast
FOR EACH ROW EXECUTE FUNCTION private.guard_forecast_insert();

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
CREATE TRIGGER forecast_mark_assignment_responded
AFTER INSERT ON private.forecast
FOR EACH ROW EXECUTE FUNCTION private.mark_forecast_assignment_responded();


CREATE OR REPLACE FUNCTION private.guard_assignment_mutation()
RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE v_batch uuid; v_state text;
BEGIN
    IF TG_OP = 'DELETE' THEN
        v_batch := OLD.batch_id;
    ELSE
        IF NEW.batch_id IS DISTINCT FROM OLD.batch_id OR
           NEW.forecaster_id IS DISTINCT FROM OLD.forecaster_id OR
           NEW.market_id IS DISTINCT FROM OLD.market_id THEN
            RAISE EXCEPTION 'clé d''assignation immuable';
        END IF;
        v_batch := OLD.batch_id;
    END IF;
    SELECT state INTO v_state FROM private.forecast_batch WHERE id = v_batch FOR UPDATE;
    IF v_state IS DISTINCT FROM 'open' THEN
        RAISE EXCEPTION 'assignations gelées après fermeture du lot';
    END IF;
    IF TG_OP = 'UPDATE' THEN
        IF OLD.responded AND NOT NEW.responded THEN
            RAISE EXCEPTION 'une réponse ne peut pas redevenir une non-réponse';
        END IF;
        IF NEW.responded AND NOT OLD.responded AND NOT EXISTS (
            SELECT 1 FROM private.forecast f
            WHERE f.batch_id = OLD.batch_id AND f.forecaster_id = OLD.forecaster_id
              AND f.market_id = OLD.market_id
        ) THEN
            RAISE EXCEPTION 'réponse déclarée sans prévision scellée';
        END IF;
        IF OLD.responded_at IS NOT NULL AND NEW.responded_at IS DISTINCT FROM OLD.responded_at THEN
            RAISE EXCEPTION 'horodatage de réponse immuable';
        END IF;
    END IF;
    IF TG_OP = 'DELETE' THEN RETURN OLD; ELSE RETURN NEW; END IF;
END $$;

CREATE TRIGGER forecast_assignment_guard
BEFORE UPDATE OR DELETE ON private.forecast_assignment
FOR EACH ROW EXECUTE FUNCTION private.guard_assignment_mutation();

CREATE OR REPLACE FUNCTION private.prevent_forecast_mutation()
RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    RAISE EXCEPTION 'prévision immuable : créer une nouvelle version dans un nouveau lot';
END $$;

CREATE TRIGGER forecast_immutable
BEFORE UPDATE OR DELETE ON private.forecast
FOR EACH ROW EXECUTE FUNCTION private.prevent_forecast_mutation();

CREATE OR REPLACE FUNCTION private.guard_batch_anchor_insert()
RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE v_state text; v_assignment_count bigint; v_inconsistent bigint;
BEGIN
    SELECT state INTO v_state FROM private.forecast_batch WHERE id = NEW.batch_id FOR UPDATE;
    IF v_state IS DISTINCT FROM 'closed' THEN
        RAISE EXCEPTION 'ancrage permis uniquement après fermeture du lot';
    END IF;
    SELECT count(*) INTO v_assignment_count FROM private.forecast_assignment WHERE batch_id = NEW.batch_id;
    IF v_assignment_count = 0 OR NEW.leaf_count <> v_assignment_count THEN
        RAISE EXCEPTION 'leaf_count doit être égal au nombre non nul d''assignations du lot';
    END IF;
    SELECT count(*) INTO v_inconsistent
    FROM private.forecast_assignment fa
    WHERE fa.batch_id = NEW.batch_id
      AND (fa.responded IS DISTINCT FROM (EXISTS (
          SELECT 1 FROM private.forecast f WHERE f.batch_id = fa.batch_id
            AND f.forecaster_id = fa.forecaster_id AND f.market_id = fa.market_id
      )));
    IF v_inconsistent > 0 THEN
        RAISE EXCEPTION 'réponses/assignations incohérentes : ancrage interdit';
    END IF;
    RETURN NEW;
END $$;

CREATE TRIGGER batch_anchor_insert_guard
BEFORE INSERT ON private.batch_anchor
FOR EACH ROW EXECUTE FUNCTION private.guard_batch_anchor_insert();

CREATE OR REPLACE FUNCTION private.guard_forecast_batch_transition()
RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF NEW.closes_at IS DISTINCT FROM OLD.closes_at OR NEW.created_at IS DISTINCT FROM OLD.created_at THEN
        RAISE EXCEPTION 'métadonnées initiales du lot immuables';
    END IF;
    IF OLD.state = NEW.state THEN
        RAISE EXCEPTION 'un lot ne peut être modifié que par une transition d''état';
    END IF;
    IF NOT (
        (OLD.state = 'open' AND NEW.state = 'closed') OR
        (OLD.state = 'closed' AND NEW.state = 'revealed') OR
        (OLD.state = 'revealed' AND NEW.state = 'scored')
    ) THEN
        RAISE EXCEPTION 'transition de lot interdite : % -> %', OLD.state, NEW.state;
    END IF;
    IF OLD.state = 'open' AND NEW.state = 'closed' THEN
        IF clock_timestamp() < OLD.closes_at THEN
            RAISE EXCEPTION 'clôture anticipée non prise en charge : le lot se ferme à closes_at (aucun mode quorum en v0.5)';
        END IF;
        IF NOT EXISTS (SELECT 1 FROM private.forecast_assignment WHERE batch_id = NEW.id) THEN
            RAISE EXCEPTION 'clôture impossible : aucune assignation dans le lot';
        END IF;
        IF EXISTS (
            SELECT 1 FROM private.forecast_assignment fa
            WHERE fa.batch_id = NEW.id
              AND (fa.responded IS DISTINCT FROM (EXISTS (
                  SELECT 1 FROM private.forecast f WHERE f.batch_id = fa.batch_id
                    AND f.forecaster_id = fa.forecaster_id AND f.market_id = fa.market_id
              )))
        ) THEN
            RAISE EXCEPTION 'clôture impossible : réponses et assignations incohérentes';
        END IF;
        NEW.closed_at := clock_timestamp();
        NEW.revealed_at := NULL;
    ELSIF OLD.state = 'closed' AND NEW.state = 'revealed' THEN
        IF NEW.closed_at IS DISTINCT FROM OLD.closed_at THEN
            RAISE EXCEPTION 'closed_at immuable au moment de la révélation';
        END IF;
        IF NOT EXISTS (SELECT 1 FROM private.batch_anchor WHERE batch_id = NEW.id) THEN
            RAISE EXCEPTION 'révélation impossible sans ancrage externe';
        END IF;
        NEW.revealed_at := clock_timestamp();
    ELSE
        IF NEW.closed_at IS DISTINCT FROM OLD.closed_at OR NEW.revealed_at IS DISTINCT FROM OLD.revealed_at THEN
            RAISE EXCEPTION 'horodatages de lot immuables hors transition correspondante';
        END IF;
    END IF;
    RETURN NEW;
END $$;

CREATE TRIGGER forecast_batch_transition_guard
BEFORE UPDATE ON private.forecast_batch
FOR EACH ROW EXECUTE FUNCTION private.guard_forecast_batch_transition();

CREATE OR REPLACE FUNCTION private.prevent_batch_anchor_mutation()
RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    RAISE EXCEPTION 'ancrage de lot immuable';
END $$;

CREATE TRIGGER batch_anchor_immutable
BEFORE UPDATE OR DELETE ON private.batch_anchor
FOR EACH ROW EXECUTE FUNCTION private.prevent_batch_anchor_mutation();

CREATE TRIGGER forecast_batch_no_delete
BEFORE DELETE ON private.forecast_batch
FOR EACH ROW EXECUTE FUNCTION private.prevent_batch_anchor_mutation();


-- ---------------------------------------------------------------------------
-- v0.6 F-s01 : TRUNCATE contournait tous les triggers ligne d'append-only/rétention de v0.5.
-- ---------------------------------------------------------------------------
CREATE OR REPLACE FUNCTION market.reject_truncate()
RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    RAISE EXCEPTION 'TRUNCATE interdit sur %.% (table append-only ou soumise à rétention)', TG_TABLE_SCHEMA, TG_TABLE_NAME;
END $$;

DO $$
DECLARE t text;
BEGIN
    FOREACH t IN ARRAY ARRAY[
        'market.source_content','market.source_observation','market.outcome','market.rules_version',
        'market.rules_version_close_event','market.effective_rules','market.market_terms_version',
        'market.market_terms_close_event','market.quote_snapshot','market.book_snapshot','market.price_tick',
        'market.platform_risk_snapshot','market.settlement_event','market.compute_env','market.combo',
        'market.combo_leg','market.logical_constraint_status_event',
        'private.subject','private.subject_wallet','private.personal_source_snapshot','private.position_snapshot',
        'private.combo_position_snapshot','private.platform_exposure_snapshot','private.risk_report',
        'private.risk_report_provenance','private.report_input','private.forecaster','private.forecast_batch',
        'private.forecast_assignment','private.batch_anchor','private.forecast','private.forecast_score',
        'private.forecaster_score_history']
    LOOP
        EXECUTE format('CREATE TRIGGER no_truncate BEFORE TRUNCATE ON %s FOR EACH STATEMENT EXECUTE FUNCTION market.reject_truncate()', t);
    END LOOP;
END $$;

-- ---------------------------------------------------------------------------
-- Index utiles
-- ---------------------------------------------------------------------------
CREATE INDEX market_status_end_idx ON market.market (status, scheduled_end);
CREATE INDEX market_event_idx ON market.market (event_id);
CREATE INDEX rules_market_valid_from_idx ON market.rules_version (market_id, valid_from DESC);
CREATE INDEX market_terms_valid_from_idx ON market.market_terms_version (market_id, valid_from DESC);
CREATE INDEX quote_observed_idx ON market.quote_snapshot (observed_at DESC);
CREATE INDEX price_observed_idx ON market.price_tick (observed_at DESC);
CREATE INDEX settlement_effective_idx ON market.settlement_event (effective_at);
CREATE INDEX book_observed_idx ON market.book_snapshot (observed_at DESC);
CREATE INDEX private_subject_retention_idx ON private.subject (retention_until);
CREATE INDEX private_position_latest_idx ON private.position_snapshot (subject_id, observed_at DESC);
CREATE INDEX private_combo_position_latest_idx ON private.combo_position_snapshot (subject_id, observed_at DESC);
CREATE INDEX private_platform_exposure_latest_idx ON private.platform_exposure_snapshot (subject_id, observed_at DESC);
CREATE INDEX private_forecast_market_time_idx ON private.forecast (market_id, submitted_at);
CREATE INDEX private_forecast_forecaster_time_idx ON private.forecast (forecaster_id, submitted_at);
CREATE INDEX private_forecast_score_block_idx ON private.forecast_score (block_id, scored_at);
CREATE INDEX private_forecaster_score_asof_idx ON private.forecaster_score_history (as_of DESC);
CREATE INDEX combo_leg_outcome_idx ON market.combo_leg (outcome_id);
CREATE INDEX constraint_member_market_idx ON market.logical_constraint_member (market_id);
CREATE INDEX constraint_member_rules_idx ON market.logical_constraint_member (rules_version_id);

COMMIT;
