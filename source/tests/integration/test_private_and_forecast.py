"""Données privées (rétention, effacement) et pipeline de prévisions (reçu, clôture, ancrage, scoring)."""
import pytest

A1 = "00000000-0000-0000-0000-0000000000a1"
A2 = "00000000-0000-0000-0000-0000000000a2"
F1 = "00000000-0000-0000-0000-0000000000f1"
B1 = "00000000-0000-0000-0000-00000000b001"


def erase(subject):
    return (f"UPDATE private.subject SET erased_at=now(), key_destroyed_at=now(), erasure_reference='ticket-1' "
            f"WHERE id='{subject}';")


# --- Sujets, rétention, effacement -------------------------------------------------------
def test_subject_cannot_be_deleted_before_verified_erasure(db):
    db.fails(f"DELETE FROM private.subject WHERE id='{A2}';", "suppression du sujet refusée")
    db.sql(erase(A2))
    db.sql(f"DELETE FROM private.subject WHERE id='{A2}';")
    assert db.one("select count(*) from private.subject") == "1"


def test_erasure_columns_are_all_or_nothing(db):
    db.fails(f"UPDATE private.subject SET erased_at=now() WHERE id='{A2}';", "subject_check")


def _snapshot(subject=A1, key="ck1"):
    return ("INSERT INTO private.personal_source_snapshot (subject_id,platform,endpoint,api_version,content_hash,payload_uri,"
            "payload_bytes,payload_key_id,request_hash,request_params_cipher,observed_at) "
            f"VALUES ('{subject}','polymarket','positions','v1',public.t_hash('p'),'mem://p',1,'{key}','h','\\x00',now());")


def test_personal_snapshot_requires_the_subject_key_and_is_retained(db):
    db.fails(_snapshot(key="wrong"), "clé de chiffrement incorrecte")
    db.sql(_snapshot())
    db.fails("UPDATE private.personal_source_snapshot SET payload_bytes=2;", "immuable")
    db.fails("DELETE FROM private.personal_source_snapshot;", "suppression refusée avant effacement")
    db.sql(erase(A1))
    db.fails(_snapshot(), "effacé")
    db.sql("DELETE FROM private.personal_source_snapshot;")


def test_position_and_exposure_snapshots_follow_the_same_retention(db):
    db.sql(f"INSERT INTO private.position_snapshot (subject_id,outcome_id,observed_at,quantity) VALUES ('{A1}',1,now(),10);")
    db.sql(f"INSERT INTO private.platform_exposure_snapshot (subject_id,platform,contract_set,collateral_unit,observed_at,quality) "
           f"VALUES ('{A1}','polymarket','main','pUSD',now(),'ok');")
    db.fails("DELETE FROM private.position_snapshot;", "suppression refusée")
    db.fails("UPDATE private.platform_exposure_snapshot SET locked_collateral=1;", "immuable")
    db.fails(f"INSERT INTO private.position_snapshot (subject_id,outcome_id,observed_at,quantity) VALUES ('{A1}',1,now(),-1);", "quantity")


def test_risk_report_is_immutable_and_retained_with_its_children(db):
    rid = "00000000-0000-0000-0000-0000000000c1"
    db.sql(f"INSERT INTO private.risk_report (id,subject_id,as_of,horizon,formula_version,input_hash,quality_status,results) "
           f"VALUES ('{rid}','{A1}',now(),'resolution','v0.6','h','validated','{{}}');"
           f"INSERT INTO private.risk_report_provenance (report_id,env_id,normalized_input_hash,horizon,tolerance_regime,review_status) "
           f"VALUES ('{rid}',1,'h','resolution','strict','not_applicable');"
           f"INSERT INTO private.report_input (report_id,kind,ref_id) VALUES ('{rid}','rules_version','1');")
    db.fails("UPDATE private.risk_report SET results='{\"x\":1}';", "immuable")
    db.fails("DELETE FROM private.risk_report;", "suppression refusée")
    db.fails("DELETE FROM private.report_input;", "suppression refusée")
    db.fails("UPDATE private.risk_report_provenance SET review_status='reviewed', reviewed_by='x';", "immuable")
    # un doublon exact (même sujet/as_of/version/hash) est refusé, y compris sujet NULL (NULLS NOT DISTINCT)
    db.sql("INSERT INTO private.risk_report (as_of,horizon,formula_version,input_hash,quality_status,results) "
           "VALUES ('2026-01-01','r','v','h','validated','{}');")
    db.fails("INSERT INTO private.risk_report (as_of,horizon,formula_version,input_hash,quality_status,results) "
             "VALUES ('2026-01-01','r','v','h','validated','{}');", "risk_report_dedup")
    db.sql("DELETE FROM private.risk_report WHERE subject_id IS NULL;")  # rapport hypothétique : supprimable


def test_report_cited_rules_version_cannot_be_closed_before_the_report(db):
    rid = "00000000-0000-0000-0000-0000000000c2"
    db.sql(f"INSERT INTO private.risk_report (id,subject_id,as_of,horizon,formula_version,input_hash,quality_status,results) "
           f"VALUES ('{rid}','{A1}','2026-08-01','resolution','v0.6','h','validated','{{}}');"
           f"INSERT INTO private.report_input (report_id,kind,ref_id) VALUES ('{rid}','rules_version','4');")
    db.fails("UPDATE market.rules_version SET valid_to='2026-07-01' WHERE id=4;", "rapport publié")


def test_f_s07_erasing_then_deleting_a_subject_with_a_forecaster_must_work(db):
    """v0.6 F-s07 : v0.5 refusait la dissociation `ON DELETE SET NULL` car le sujet n'existait déjà plus."""
    db.sql(erase(A1))
    db.sql(f"DELETE FROM private.subject WHERE id='{A1}';")
    assert db.one(f"select subject_id is null from private.forecaster where id='{F1}'") == "t"
    db.fails(f"UPDATE private.forecaster SET handle_cipher='\\x09' WHERE id='{F1}';", "immuable")


def test_forecaster_keys_must_match_the_subject(db):
    db.fails(f"INSERT INTO private.forecaster (subject_id,handle_hmac,handle_hmac_key_id,handle_cipher,cipher_key_id) "
             f"VALUES ('{A2}','\\x05','hk1','\\x06','ck2');", "clés non liées")
    db.fails(f"INSERT INTO private.forecaster (subject_id,handle_hmac,handle_hmac_key_id,handle_cipher,cipher_key_id) "
             f"VALUES ('{A1}','\\x01','hk1','\\x06','ck1');", "forecaster_handle_hmac_uq")


# --- Pipeline de prévisions -----------------------------------------------------------
BATCH = (f"INSERT INTO private.forecast_batch (id,closes_at) VALUES ('{B1}', clock_timestamp() + interval '3 seconds');"
         f"INSERT INTO private.forecast_assignment (batch_id,forecaster_id,market_id) VALUES ('{B1}','{F1}',1),('{B1}','{F1}',2);")


def forecast(market=1, p="0.65", p_market="0.39", snapshot=1, key="ck1", supersedes="NULL", batch=B1):
    return ("INSERT INTO private.forecast (batch_id,forecaster_id,market_id,p,p_market,p_market_snapshot_id,thesis_cipher,"
            "falsifiers_cipher,payload_key_id,receipt_hash,supersedes) "
            f"VALUES ('{batch}','{F1}',{market},{p},{p_market},{snapshot},'\\x0a0b','\\x0c0d','{key}',repeat('0',64),{supersedes});")


RECEIPT_CHECK = """
SELECT f.receipt_hash = encode(digest(convert_to(jsonb_build_object(
  'forecast_id', f.id, 'batch_id', f.batch_id, 'forecaster_id', f.forecaster_id, 'market_id', f.market_id,
  'assigned_at_epoch_us', floor(extract(epoch FROM fa.assigned_at) * 1000000)::bigint,
  'effective_rules_id', er.id, 'effective_rules_hash', er.rules_hash,
  'market_terms_version_id', mt.id, 'market_terms_hash', mt.terms_hash, 'p_basis', mt.p_basis,
  'p', f.p, 'p_market', f.p_market, 'p_market_snapshot_id', f.p_market_snapshot_id,
  'thesis_cipher_sha256', encode(digest(f.thesis_cipher,'sha256'),'hex'),
  'falsifiers_cipher_sha256', encode(digest(f.falsifiers_cipher,'sha256'),'hex'),
  'payload_key_id', f.payload_key_id,
  'submitted_at_epoch_us', floor(extract(epoch FROM f.submitted_at) * 1000000)::bigint,
  'supersedes', f.supersedes)::text, 'UTF8'), 'sha256'), 'hex')
FROM private.forecast f
JOIN private.forecast_assignment fa USING (batch_id, forecaster_id, market_id)
JOIN market.effective_rules er ON er.market_id = f.market_id
JOIN market.market_terms_version mt ON mt.market_id = f.market_id
WHERE f.id = (SELECT max(id) FROM private.forecast);
"""


def test_receipt_hash_is_recomputed_and_verifiable(db):
    db.sql(BATCH + forecast())
    assert db.one("select receipt_hash <> repeat('0',64) from private.forecast") == "t"
    assert db.one(RECEIPT_CHECK) == "t"
    assert db.one("select responded and responded_at is not null from private.forecast_assignment where market_id=1") == "t"
    assert db.one("select submitted_at <= clock_timestamp() from private.forecast") == "t"


@pytest.mark.parametrize("kwargs, message", [
    (dict(key="ck2"), "clé de chiffrement"),
    (dict(p_market="0.50"), "p_market ne correspond pas"),
    (dict(market=3), "assignation absente"),
    (dict(p="1.0"), "forecast_p_check"),
])
def test_forecast_inputs_are_validated(db, kwargs, message):
    db.fails(BATCH + forecast(**kwargs), message)


def test_second_forecast_for_the_same_assignment_and_immutability(db):
    db.sql(BATCH + forecast())
    db.fails(forecast(), "déjà répondue")
    db.fails("UPDATE private.forecast SET p=0.9;", "immuable")
    db.fails("DELETE FROM private.forecast;", "immuable")


def test_quote_must_be_reliable_past_and_attached_to_the_market(db):
    db.sql(BATCH)
    db.sql("INSERT INTO market.quote_snapshot (market_id,outcome_id,source_observation_id,observed_at,bid,ask,mid,quality) "
           "VALUES (1,1,1,'2026-06-02 13:00+00',0.38,0.40,0.39,'stale'),(1,1,1,now() + interval '1 day',0.38,0.40,0.39,'ok');")
    db.fails(forecast(snapshot=2), "non fiable")
    db.fails(forecast(snapshot=3), "futur")
    db.sql("INSERT INTO market.quote_snapshot (market_id,outcome_id,source_observation_id,observed_at,mid,quality) "
           "VALUES (2,3,1,'2026-06-02 12:00+00',0.39,'ok');")
    db.fails(forecast(snapshot=4), "")  # cote d'un autre marché


def test_f_s09_quote_of_the_no_token_cannot_serve_as_p_market(db):
    """v0.6 F-s09 : p est P(YES) ; une cote du token NO (mid 0,61) était acceptée comme p_market."""
    db.sql(BATCH)
    db.sql("INSERT INTO market.quote_snapshot (market_id,outcome_id,source_observation_id,observed_at,bid,ask,mid,quality) "
           "VALUES (1,2,1,'2026-06-02 12:30+00',0.60,0.62,0.61,'ok');")
    db.fails(forecast(snapshot=2, p_market="0.61"), "token YES")


def test_f_s10_supersedes_must_be_same_forecaster_market_and_an_earlier_batch(db):
    """v0.6 F-s10 : `supersedes` pouvait pointer vers n'importe quelle prévision."""
    db.sql(BATCH + forecast(market=1))
    db.sql("INSERT INTO market.quote_snapshot (market_id,outcome_id,source_observation_id,observed_at,mid,quality) "
           "VALUES (2,3,1,'2026-06-02 12:00+00',0.39,'ok');")
    db.fails(forecast(market=2, snapshot=2, supersedes="1"), "supersedes")


def test_assignment_rules(db):
    db.sql(BATCH)
    db.fails(f"UPDATE private.forecast_assignment SET responded=true, responded_at=now() WHERE market_id=1;", "sans prévision scellée")
    db.fails(f"UPDATE private.forecast_assignment SET market_id=3;", "clé d'assignation immuable")
    db.fails(f"INSERT INTO private.forecast_assignment (batch_id,forecaster_id,market_id) VALUES ('{B1}','{F1}',1);", "forecast_assignment_pkey")


def test_batch_must_start_open_in_the_future_and_never_closes_early(db):
    db.fails(f"INSERT INTO private.forecast_batch (id,closes_at) VALUES ('{B1}', now() - interval '1 hour');", "échéance future")
    db.fails(f"INSERT INTO private.forecast_batch (id,closes_at,state) VALUES ('{B1}', now() + interval '1 hour','closed');", "créé ouvert")
    db.sql(BATCH)
    db.fails(f"UPDATE private.forecast_batch SET state='closed';", "clôture anticipée")
    db.fails(f"UPDATE private.forecast_batch SET closes_at=closes_at + interval '1 day';", "immuables")
    db.fails("DELETE FROM private.forecast_batch;", "ancrage de lot immuable")


def test_batch_lifecycle_close_anchor_reveal_score(db):
    # Un répondant (marché 1), un non-répondant (marché 2) : la non-réponse est observée, pas supprimée.
    db.sql(BATCH + forecast(market=1) + "SELECT pg_sleep(3.3);")
    db.fails(forecast(market=2, snapshot=1), "hors délai")                                   # après closes_at
    db.fails(f"INSERT INTO private.forecast_assignment (batch_id,forecaster_id,market_id) VALUES ('{B1}','{F1}',3);", "hors délai")
    db.fails(f"INSERT INTO private.batch_anchor (batch_id,merkle_root,leaf_count,tree_version,provider,anchor_ref,anchored_at) "
             f"VALUES ('{B1}',repeat('a',64),2,'t1','p','r',now());", "après fermeture")   # lot encore ouvert
    db.sql(f"UPDATE private.forecast_batch SET state='closed' WHERE id='{B1}';")
    assert db.one("select closed_at is not null and revealed_at is null from private.forecast_batch") == "t"
    db.fails("UPDATE private.forecast_assignment SET nonresponse_code='declined' WHERE market_id=2;", "gelées")
    db.fails(f"UPDATE private.forecast_batch SET state='revealed' WHERE id='{B1}';", "sans ancrage externe")
    anchor = ("INSERT INTO private.batch_anchor (batch_id,merkle_root,leaf_count,tree_version,provider,anchor_ref,anchored_at) "
              f"VALUES ('{B1}',repeat('a',64),{{n}},'t1','p','r',now());")
    db.fails(anchor.format(n=1), "leaf_count")
    db.sql(anchor.format(n=2))
    db.fails("UPDATE private.batch_anchor SET provider='x';", "immuable")
    db.fails(f"UPDATE private.forecast_batch SET state='scored' WHERE id='{B1}';", "transition de lot interdite")
    db.sql(f"UPDATE private.forecast_batch SET state='revealed' WHERE id='{B1}';")
    assert db.one("select revealed_at >= closed_at from private.forecast_batch") == "t"
    db.sql(f"UPDATE private.forecast_batch SET state='scored' WHERE id='{B1}';")
    db.fails(f"UPDATE private.forecast_batch SET state='open' WHERE id='{B1}';", "transition de lot interdite")


def _settled(db):
    db.sql("BEGIN; INSERT INTO market.settlement_event (outcome_id,payout,stage,effective_at,source_observation_id) VALUES "
           "(1,1,'final','2026-09-01',1),(2,0,'final','2026-09-01',1); COMMIT;")


def _score(settlement=1, outcome=1, brier="0.1225", log_loss="0.4307829161", mkt="0.3721", eligible="true", reason="NULL"):
    return ("INSERT INTO private.forecast_score (forecast_id,settlement_event_id,outcome_value,scoring_eligible,exclusion_reason,"
            f"brier,log_loss,market_brier,scoring_version) VALUES (1,{settlement},{outcome},{eligible},{reason},"
            f"{brier},{log_loss},{mkt},'v1');")


def test_score_must_match_forecast_and_final_settlement(db):
    db.sql(BATCH + forecast(market=1))
    db.fails(_score(), "résolution absente")                       # pas encore de règlement final
    _settled(db)
    db.fails(_score(brier="0.2"), "incompatibles")
    db.fails(_score(outcome=0), "outcome_value diffère")
    db.sql(_score())
    db.fails(_score(), "duplicate key")
    db.fails("UPDATE private.forecast_score SET brier=0;", "append-only")
    db.fails(_score().replace("'v1'", "'v2'").replace("true", "false"), "raison d'exclusion")


def test_f_s08_score_cannot_use_the_no_token_settlement(db):
    """v0.6 F-s08 : p est P(YES) ; le règlement du token NO (payout 0) inversait le score au lieu d'être refusé."""
    db.sql(BATCH + forecast(market=1))
    _settled(db)
    db.fails(_score(settlement=2, outcome=0, brier="0.4225", log_loss="1.0498221245", mkt="0.1521"), "token YES")


def test_assignment_nonresponse_is_cleared_when_forecast_is_submitted(db):
    # Marché 1 : la seule cote du seed (id 1) est une cote YES de ce marché ; le garde
    # `guard_forecast_insert` refuse un p_market_snapshot rattaché à un autre marché.
    db.sql(BATCH + "UPDATE private.forecast_assignment SET nonresponse_code='declined' WHERE market_id=1;" + forecast(market=1))
    assert db.one("SELECT responded AND responded_at IS NOT NULL AND nonresponse_code IS NULL "
                  "FROM private.forecast_assignment WHERE market_id=1") == "t"
    db.fails("UPDATE private.forecast_assignment SET nonresponse_code='declined' WHERE market_id=1;",
             "check constraint")
