-- Données de base des tests d'intégration (jamais livrées avec le schéma).
-- Identités : marchés 1-3 = polymarket (événement 1), marché 4 = kalshi (événement 2).
-- Issues : marché m => YES = 2m-1, NO = 2m.
CREATE FUNCTION public.t_hash(t text) RETURNS text LANGUAGE sql IMMUTABLE AS
$$ SELECT encode(digest(convert_to(t,'UTF8'),'sha256'),'hex') $$;

CREATE FUNCTION public.t_terms_hash(p_market bigint, p_from timestamptz, p_tick numeric, p_fee numeric,
    p_cat text, p_unit text, p_cs text, p_basis text) RETURNS text LANGUAGE sql AS $$
 SELECT encode(digest(convert_to(jsonb_build_object(
   'market_id', p_market,
   'valid_from_epoch_us', floor(extract(epoch from p_from) * 1000000)::bigint,
   'tick_size', p_tick::numeric(18,10), 'fee_rate', p_fee::numeric(18,10),
   'fee_category', p_cat, 'collateral_unit', p_unit, 'contract_set', p_cs, 'p_basis', p_basis
 )::text,'UTF8'),'sha256'),'hex') $$;

-- roles_v0.6.sql révoque EXECUTE par défaut sur les nouvelles fonctions ; ces deux
-- auxiliaires de test sont appelés par les rôles de service, il faut donc les autoriser.
GRANT EXECUTE ON FUNCTION public.t_hash(text) TO PUBLIC;
GRANT EXECUTE ON FUNCTION public.t_terms_hash(bigint, timestamptz, numeric, numeric, text, text, text, text) TO PUBLIC;

INSERT INTO market.source_content VALUES (public.t_hash('c1'), 'mem://c1', 10, 'application/json');
INSERT INTO market.source_observation (platform, endpoint, api_version, content_hash, request_hash, observed_at)
VALUES ('polymarket','gamma/markets','v1',public.t_hash('c1'),'r1','2026-06-01 00:00+00'),   -- 1
       ('kalshi','markets','v2',public.t_hash('c1'),'r2','2026-06-01 00:00+00'),             -- 2
       ('polymarket','clob/book','v2',public.t_hash('c1'),'r3','2026-06-02 12:00+00');       -- 3

INSERT INTO market.event (title) VALUES ('Événement 1'), ('Événement 2');
INSERT INTO market.event_platform_ref (event_id, platform, platform_event_id, neg_risk, exhaustiveness,
        exhaustiveness_evidence, exhaustiveness_snapshot_id, source_observation_id)
VALUES (1,'polymarket','PE1',true,'explicit_complete','les règles listent toutes les issues',1,1),
       (2,'kalshi','KE1',false,'unknown',NULL,NULL,2);

BEGIN;
INSERT INTO market.market (event_id, platform, platform_market_id, question, status, source_observation_id)
VALUES (1,'polymarket','M1','Q1','open',1), (1,'polymarket','M2','Q2','open',1),
       (1,'polymarket','M3','Q3','open',1), (2,'kalshi','K1','Q4','open',2);
INSERT INTO market.outcome (market_id, token_id, side)
SELECT m, 'tok'||m||'_'||s, s FROM generate_series(1,4) m, (VALUES (1),(-1)) v(s) ORDER BY m, s DESC;
COMMIT;

INSERT INTO market.rules_version (market_id, kind, rules_text, rules_text_nfkc, rules_hash, snapshot_id, valid_from)
SELECT m, 'original', 'R'||m, 'R'||m, public.t_hash('R'||m), CASE WHEN m=4 THEN 2 ELSE 1 END, '2026-01-01 00:00+00'
FROM generate_series(1,4) m;
INSERT INTO market.effective_rules (market_id, as_of, rules_text, rules_hash, component_version_ids)
SELECT m, '2026-06-01 00:00+00', '[original] R'||m, public.t_hash('[original] R'||m), ARRAY[m::bigint]
FROM generate_series(1,3) m;

INSERT INTO market.market_terms_version (market_id, valid_from, tick_size, fee_rate, fee_category, collateral_unit,
       contract_set, p_basis, source_observation_id, terms_hash)
SELECT m, '2026-01-01 00:00+00', 0.01, 0.05, 'politics', 'pUSD', 'main', 'mid', 1,
       public.t_terms_hash(m, '2026-01-01 00:00+00', 0.01, 0.05, 'politics', 'pUSD', 'main', 'mid')
FROM generate_series(1,3) m;

INSERT INTO market.quote_snapshot (market_id, outcome_id, source_observation_id, observed_at, bid, ask, mid, last, tick_size, quality)
VALUES (1, 1, 1, '2026-06-02 12:00+00', 0.38, 0.40, 0.39, 0.39, 0.01, 'ok');

INSERT INTO private.subject (id, hmac_key_id, cipher_key_id, legal_basis, consent_at, retention_until)
VALUES ('00000000-0000-0000-0000-0000000000a1','hk1','ck1','consent', now(), now() + interval '1 year'),
       ('00000000-0000-0000-0000-0000000000a2','hk2','ck2','consent', now(), now() + interval '1 year');
INSERT INTO private.forecaster (id, subject_id, handle_hmac, handle_hmac_key_id, handle_cipher, cipher_key_id)
VALUES ('00000000-0000-0000-0000-0000000000f1','00000000-0000-0000-0000-0000000000a1','\x01','hk1','\x02','ck1');
INSERT INTO market.compute_env (env_hash, code_commit, dependency_lock_hash, python_version, numpy_version,
       scipy_version, blas_lapack_info, rng_algorithm)
VALUES (public.t_hash('env1'),'abc123',public.t_hash('lock'),'3.13','2.5.3','1.18.1','{}','pcg64');
