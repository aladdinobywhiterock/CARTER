"""Moindre privilège et RLS (schema/roles_v0.6.sql). Les rôles sont testés par SET ROLE depuis le propriétaire."""
import pytest
from pathlib import Path
from conftest import ROOT

A1 = "00000000-0000-0000-0000-0000000000a1"
A2 = "00000000-0000-0000-0000-0000000000a2"


def as_role(role, script, setting=None):
    pre = f"SET ROLE {role};" + (f" SET polyrisk.subject_id = '{setting}';" if setting else "")
    return pre + script


def test_public_has_no_access(db):
    db.sql("CREATE ROLE stranger NOLOGIN;")
    db.fails("SET ROLE stranger; SELECT * FROM market.market;", "permission denied")
    db.fails("SET ROLE stranger; SELECT * FROM private.subject;", "permission denied")


def test_market_reader_is_read_only(db):
    assert db.one(as_role("polyrisk_market_reader", "SELECT count(*) FROM market.market;")) == "4"
    db.fails(as_role("polyrisk_market_reader", "UPDATE market.market SET status='closed';"), "permission denied")
    db.fails(as_role("polyrisk_market_reader", "SELECT * FROM private.position_snapshot;"), "permission denied")


def test_ingest_can_write_market_data_and_close_versions_through_definer_triggers(db):
    ins = as_role("polyrisk_ingest",
                  "INSERT INTO market.source_observation (platform,endpoint,api_version,content_hash,request_hash,request_params,observed_at) "
                  "VALUES ('polymarket','e','v',public.t_hash('c1'),'x','{\"limit\":5}',now());")
    db.sql(ins)
    db.fails(as_role("polyrisk_ingest", "INSERT INTO market.source_observation (platform,endpoint,api_version,content_hash,request_hash,request_params,observed_at) "
                     "VALUES ('polymarket','e','v',public.t_hash('c1'),'y','{\"wallet\":1}',now());"), "request_params_check")
    # clôture d'une version de règles : exige de lire private.report_input (garde SECURITY DEFINER) et d'écrire l'audit
    db.sql(as_role("polyrisk_ingest", "UPDATE market.market_terms_version SET valid_to='2026-07-01' WHERE market_id=1;"))
    assert db.one("select count(*) from market.market_terms_close_event") == "1"
    db.fails(as_role("polyrisk_ingest", "UPDATE market.logical_constraint SET status='confirmed';"), "permission denied")
    db.fails(as_role("polyrisk_ingest", "SELECT * FROM private.subject;"), "permission denied")
    db.fails(as_role("polyrisk_ingest", "DELETE FROM market.market;"), "permission denied")


def test_new_rules_invalidate_constraints_even_though_ingest_cannot_touch_them(db):
    db.sql("BEGIN; INSERT INTO market.logical_constraint (kind,status,evidence) VALUES ('implies','unvalidated','e'); "
           "INSERT INTO market.logical_constraint_member VALUES (1,1,1,1),(1,2,2,2); "
           "UPDATE market.logical_constraint SET status='confirmed', reviewed_by='alice'; COMMIT;")
    db.sql(as_role("polyrisk_ingest", "UPDATE market.rules_version SET valid_to='2026-07-01' WHERE id=1; "
                   "INSERT INTO market.rules_version (market_id,kind,rules_text,rules_text_nfkc,rules_hash,snapshot_id,valid_from) "
                   "VALUES (1,'amendment','n','n',public.t_hash('n'),1,'2026-07-01');"))
    assert db.one("select status from market.logical_constraint") == "invalidated"
    assert db.one("select count(*) from market.logical_constraint_status_event") == "3"


def test_curator_confirms_constraints_but_cannot_write_market_observations(db):
    db.sql(as_role("polyrisk_curator", "BEGIN; INSERT INTO market.logical_constraint (kind,status,evidence) VALUES ('implies','unvalidated','e'); "
                   "INSERT INTO market.logical_constraint_member VALUES (1,1,1,1),(1,2,2,2); "
                   "UPDATE market.logical_constraint SET status='confirmed', reviewed_by='alice'; COMMIT;"))
    assert db.one("select status from market.logical_constraint") == "confirmed"
    db.fails(as_role("polyrisk_curator", "INSERT INTO market.quote_snapshot (market_id,outcome_id,source_observation_id,observed_at,quality) "
                     "VALUES (1,1,1,now(),'empty');"), "permission denied")


def _positions(db):
    db.sql("INSERT INTO private.position_snapshot (subject_id,outcome_id,observed_at,quantity) VALUES "
           f"('{A1}',1,now(),10),('{A2}',3,now(),20);")


def test_rls_scopes_engine_reads_to_the_declared_subject(db):
    _positions(db)
    q = "SELECT coalesce(sum(quantity),0) FROM private.position_snapshot;"
    assert db.one(as_role("polyrisk_engine", q, A1)) == "10.00000000"
    assert db.one(as_role("polyrisk_engine", q, A2)) == "20.00000000"
    assert db.one(as_role("polyrisk_engine", q)) == "0"          # GUC absent : aucune ligne
    db.fails(as_role("polyrisk_engine", "DELETE FROM private.position_snapshot;", A1), "permission denied")


def test_rls_private_ingest_can_only_insert_for_its_subject(db):
    ok = (f"INSERT INTO private.position_snapshot (subject_id,outcome_id,observed_at,quantity) VALUES ('{A1}',1,now(),5);")
    db.sql(as_role("polyrisk_private_ingest", ok, A1))
    db.fails(as_role("polyrisk_private_ingest", ok, A2), "row-level security")
    db.fails(as_role("polyrisk_private_ingest", ok), "row-level security")
    db.fails(as_role("polyrisk_private_ingest", "SELECT * FROM private.position_snapshot;", A1), "permission denied")


def test_engine_publishes_reports_for_its_subject_only(db):
    ins = ("INSERT INTO private.risk_report (subject_id,as_of,horizon,formula_version,input_hash,quality_status,results) "
           "VALUES ({s},now(),'resolution','v0.6','h','validated','{{}}');")
    db.sql(as_role("polyrisk_engine", ins.format(s=f"'{A1}'"), A1))
    db.sql(as_role("polyrisk_engine", ins.format(s="NULL").replace("'h'", "'h2'")))       # rapport hypothétique
    db.fails(as_role("polyrisk_engine", ins.format(s=f"'{A2}'").replace("'h'", "'h3'"), A1), "row-level security")
    db.fails(as_role("polyrisk_engine", "UPDATE private.risk_report SET results='{}';", A1), "permission denied")


def test_privacy_role_erases_then_deletes_but_cannot_read_forecast_content(db):
    _positions(db)
    db.fails(as_role("polyrisk_privacy", f"DELETE FROM private.subject WHERE id='{A1}';"), "suppression du sujet refusée")
    db.sql(as_role("polyrisk_privacy", f"UPDATE private.subject SET erased_at=now(), key_destroyed_at=now(), erasure_reference='t1' WHERE id='{A1}'; "
                   f"DELETE FROM private.subject WHERE id='{A1}';"))
    assert db.one("select count(*) from private.position_snapshot") == "1"                    # seul A2 reste
    db.fails(as_role("polyrisk_privacy", "SELECT * FROM private.forecast;"), "permission denied")


def test_forecast_api_cannot_read_or_reveal_its_own_submissions(db):
    batch = "00000000-0000-0000-0000-00000000b002"
    f1 = "00000000-0000-0000-0000-0000000000f1"
    # Batch operator crée le lot et l'assignation.
    db.sql(as_role("polyrisk_batch_operator",
        f"INSERT INTO private.forecast_batch (id,closes_at) VALUES ('{batch}', clock_timestamp() + interval '3 seconds');"
        f"INSERT INTO private.forecast_assignment (batch_id,forecaster_id,market_id) VALUES ('{batch}','{f1}',1);"))
    # Le service soumet des prévisions et ne lit que les assignations de son propre sujet via RLS.
    script = ("SELECT forecast_id || '|' || to_char(submitted_at AT TIME ZONE 'UTC','YYYY-MM-DD\"T\"HH24:MI:SS.US') || '|' || receipt_hash "
              "FROM private.submit_forecast("
              f"'{batch}','{f1}',1,0.6,0.39,1,'\\x01','\\x02','ck1',NULL);")
    receipt = db.one(as_role("polyrisk_forecast_api", script, A1))
    assert len(receipt.split('|')) == 3 and len(receipt.split('|')[2]) == 64
    assert db.one("SELECT count(*) FROM pg_policies WHERE schemaname='private' "
                  "AND tablename='forecast' AND policyname='forecast_api_insert_open';") == "0"
    assert db.one("select responded from private.forecast_assignment") == "t"  # trigger SECURITY DEFINER
    assert db.one(as_role("polyrisk_forecast_api", "SELECT count(*) FROM private.forecast_assignment;", A1)) == "1"
    assert db.one(as_role("polyrisk_forecast_api", "SELECT count(*) FROM private.forecast_assignment;", A2)) == "0"
    db.fails(as_role("polyrisk_forecast_api", "UPDATE private.forecast SET p=0.1;"), "permission denied")
    db.fails(as_role("polyrisk_forecast_api", "INSERT INTO private.forecast (batch_id,forecaster_id,market_id,p,p_market,p_market_snapshot_id,thesis_cipher,falsifiers_cipher,payload_key_id,receipt_hash) "
                     f"VALUES ('{batch}','{f1}',1,0.6,0.39,1,'\\x01','\\x02','ck1',repeat('0',64));", A1), "permission denied")
    db.fails(as_role("polyrisk_forecast_api", "SELECT * FROM private.forecast;"), "permission denied")
    assert db.one(as_role("polyrisk_forecast_api", "SELECT count(*) FROM private.forecast_assignment;", A2)) == "0"
    db.fails(as_role("polyrisk_forecast_api", "INSERT INTO private.forecast_assignment (batch_id,forecaster_id,market_id) "
                     f"VALUES ('{batch}','{f1}',1);", A1), "permission denied")
    db.fails(as_role("polyrisk_forecast_api", "SELECT * FROM private.batch_anchor;", A1), "permission denied")
    db.fails(as_role("polyrisk_forecast_api", "SELECT * FROM private.forecaster;", A1), "permission denied")
    db.fails(as_role("polyrisk_forecast_api", "SELECT * FROM private.subject;", A1), "permission denied")
    db.fails(as_role("polyrisk_forecast_api", f"UPDATE private.forecast_batch SET state='closed' WHERE id='{batch}';"), "permission denied")
    db.fails(as_role("polyrisk_forecast_api", "SELECT * FROM private.position_snapshot;"), "permission denied")
    db.fails(as_role("polyrisk_forecast_api", "SELECT legal_basis FROM private.subject;"), "permission denied")
    assert db.one(as_role("polyrisk_scorer", "SELECT count(id) FROM private.forecast;")) == "0"


def test_scorer_can_read_forecasts_only_after_batch_reveal(db):
    batch = "00000000-0000-0000-0000-00000000b003"
    forecaster = "00000000-0000-0000-0000-0000000000f1"
    db.sql(as_role("polyrisk_batch_operator",
        f"INSERT INTO private.forecast_batch (id,closes_at) VALUES ('{batch}', clock_timestamp() + interval '3 seconds');"
        f"INSERT INTO private.forecast_assignment (batch_id,forecaster_id,market_id) VALUES ('{batch}','{forecaster}',1);"))
    insert = ("SELECT * FROM private.submit_forecast("
              f"'{batch}','{forecaster}',1,0.6,0.39,1,'\\x01','\\x02','ck1',NULL);")
    db.sql(as_role("polyrisk_forecast_api", insert, A1))
    assert db.one(as_role("polyrisk_scorer", f"SELECT count(id) FROM private.forecast WHERE batch_id='{batch}';")) == "0"
    db.sql(as_role("polyrisk_batch_operator", "SELECT pg_sleep(3.3);"
                   f"UPDATE private.forecast_batch SET state='closed' WHERE id='{batch}';"))
    db.sql(as_role("polyrisk_batch_operator",
        f"INSERT INTO private.batch_anchor (batch_id,merkle_root,leaf_count,tree_version,provider,anchor_ref,anchored_at) "
        f"VALUES ('{batch}',repeat('a',64),1,'t1','test','ref',now());"
        f"UPDATE private.forecast_batch SET state='revealed' WHERE id='{batch}';"))
    assert db.one(as_role("polyrisk_scorer", f"SELECT count(id) FROM private.forecast WHERE batch_id='{batch}';")) == "1"
    assert db.one(as_role("polyrisk_scorer", f"SELECT count(*) FROM private.forecast_assignment WHERE batch_id='{batch}';")) == "1"
    db.fails(as_role("polyrisk_forecast_api", "SELECT * FROM private.forecast;"), "permission denied")
    db.fails(as_role("polyrisk_batch_operator", "SELECT * FROM private.forecast;"), "permission denied")



def test_scorer_has_only_minimal_forecaster_columns(db):
    assert db.one(as_role("polyrisk_scorer", "SELECT count(id) FROM private.forecaster;")) == "1"
    assert db.one(as_role("polyrisk_scorer", "SELECT count(created_at) FROM private.forecaster;")) == "1"
    db.fails(as_role("polyrisk_scorer", "SELECT subject_id FROM private.forecaster;"), "permission denied")
    db.fails(as_role("polyrisk_scorer", "SELECT handle_cipher FROM private.forecaster;"), "permission denied")
    db.fails(as_role("polyrisk_scorer", "SELECT id FROM private.subject;"), "permission denied")
    db.fails(as_role("polyrisk_scorer", "SELECT cipher_key_id FROM private.subject;"), "permission denied")
    db.fails(as_role("polyrisk_forecast_api", "SELECT legal_basis FROM private.subject;"), "permission denied")
    db.fails(as_role("polyrisk_batch_operator", "SELECT consent_at FROM private.subject;"), "permission denied")
    db.fails(as_role("polyrisk_scorer", "UPDATE private.forecaster SET verified_at=now();"), "permission denied")
    db.fails(as_role("polyrisk_scorer", "SELECT thesis_cipher FROM private.forecast;"), "permission denied")
    db.fails(as_role("polyrisk_scorer", "SELECT falsifiers_cipher FROM private.forecast;"), "permission denied")
    db.fails(as_role("polyrisk_scorer", "SELECT * FROM private.forecast;"), "permission denied")
    assert db.one("SELECT has_column_privilege('polyrisk_scorer','private.forecast','p','SELECT');") == "t"
    assert db.one("SELECT has_column_privilege('polyrisk_scorer','private.forecast','thesis_cipher','SELECT');") == "f"

def test_crowd_roles_have_only_narrow_dml_privileges(db):
    # The batch operator cannot forge response state or mutate batch/assignment identity.
    db.fails(as_role("polyrisk_batch_operator",
        "INSERT INTO private.forecast_assignment (batch_id,forecaster_id,market_id,responded) "
        "VALUES ('00000000-0000-0000-0000-00000000b004','00000000-0000-0000-0000-0000000000f1',1,true);"),
        "permission denied")
    db.fails(as_role("polyrisk_batch_operator", "UPDATE private.forecast_assignment SET responded=true;"),
             "permission denied")
    db.fails(as_role("polyrisk_batch_operator", "UPDATE private.forecast_batch SET closes_at=now();"),
             "permission denied")
    # The scorer is read-only on forecasts/assignments/batches; append-only scores are separate.
    for stmt in ("INSERT INTO private.forecast_batch (id,closes_at) VALUES (gen_random_uuid(),now()+interval '1 hour');",
                 "UPDATE private.forecast SET p=0.2;", "DELETE FROM private.forecast_assignment;"):
        db.fails(as_role("polyrisk_scorer", stmt), "permission denied")


def test_batch_operator_can_record_only_controlled_nonresponse_fields(db):
    batch = "00000000-0000-0000-0000-00000000b004"
    forecaster = "00000000-0000-0000-0000-0000000000f1"
    db.sql(as_role("polyrisk_batch_operator",
        f"INSERT INTO private.forecast_batch (id,closes_at) VALUES ('{batch}', clock_timestamp() + interval '30 seconds');"
        f"INSERT INTO private.forecast_assignment (batch_id,forecaster_id,market_id) VALUES ('{batch}','{forecaster}',1);"
        f"UPDATE private.forecast_assignment SET nonresponse_code='declined' WHERE batch_id='{batch}';"))
    assert db.one(as_role("polyrisk_batch_operator",
        f"SELECT nonresponse_code FROM private.forecast_assignment WHERE batch_id='{batch}';")) == "declined"
    db.fails(as_role("polyrisk_batch_operator",
        f"UPDATE private.forecast_assignment SET responded=true WHERE batch_id='{batch}';"), "permission denied")
    db.fails(as_role("polyrisk_batch_operator", "SELECT * FROM private.forecast;"), "permission denied")


def test_submit_forecast_procedure_rejects_missing_assignment_and_closed_batch(db):
    f1 = "00000000-0000-0000-0000-0000000000f1"
    missing = "00000000-0000-0000-0000-00000000b006"
    db.sql(as_role("polyrisk_batch_operator",
        f"INSERT INTO private.forecast_batch (id,closes_at) VALUES ('{missing}', clock_timestamp() + interval '30 seconds');"))
    absent_assignment = ("SELECT * FROM private.submit_forecast("
                         f"'{missing}','{f1}',1,0.6,0.39,1,'\\x01','\\x02','ck1',NULL);")
    db.fails(as_role("polyrisk_forecast_api", absent_assignment, A1), "assignation absente")

    closed = "00000000-0000-0000-0000-00000000b007"
    db.sql(as_role("polyrisk_batch_operator",
        f"INSERT INTO private.forecast_batch (id,closes_at) VALUES ('{closed}', clock_timestamp() + interval '1 second');"
        f"INSERT INTO private.forecast_assignment (batch_id,forecaster_id,market_id) VALUES ('{closed}','{f1}',1);"))
    db.sql(as_role("polyrisk_batch_operator", "SELECT pg_sleep(1.2);"
        f"UPDATE private.forecast_batch SET state='closed' WHERE id='{closed}';"))
    closed_submit = ("SELECT * FROM private.submit_forecast("
                     f"'{closed}','{f1}',1,0.6,0.39,1,'\\x01','\\x02','ck1',NULL);")
    db.fails(as_role("polyrisk_forecast_api", closed_submit, A1), "lot fermé")


def test_forecast_api_cannot_submit_for_another_subject(db):
    batch = "00000000-0000-0000-0000-00000000b005"
    forecaster = "00000000-0000-0000-0000-0000000000f1"  # lié à A1 dans seed.sql
    db.sql(as_role("polyrisk_batch_operator",
        f"INSERT INTO private.forecast_batch (id,closes_at) VALUES ('{batch}', clock_timestamp() + interval '30 seconds');"
        f"INSERT INTO private.forecast_assignment (batch_id,forecaster_id,market_id) VALUES ('{batch}','{forecaster}',1);"))
    insert = ("SELECT * FROM private.submit_forecast("
              f"'{batch}','{forecaster}',1,0.6,0.39,1,'\\x01','\\x02','ck1',NULL);")
    db.fails(as_role("polyrisk_forecast_api", insert, A2), "forecaster non autorisé")


def test_future_tables_and_functions_are_not_public_by_default(db):
    db.sql("SET ROLE polyrisk_owner; "
           "CREATE TABLE private.default_privilege_probe (id bigint GENERATED ALWAYS AS IDENTITY); "
           "CREATE FUNCTION private.default_privilege_probe_fn() RETURNS integer "
           "LANGUAGE sql IMMUTABLE AS $$ SELECT 1 $$;")
    table_public = db.one("SELECT EXISTS (SELECT 1 FROM pg_class c CROSS JOIN LATERAL "
                          "aclexplode(coalesce(c.relacl, acldefault('r', c.relowner))) a "
                          "WHERE c.oid='private.default_privilege_probe'::regclass AND a.grantee=0);")
    function_public = db.one("SELECT EXISTS (SELECT 1 FROM pg_proc p CROSS JOIN LATERAL "
                             "aclexplode(coalesce(p.proacl, acldefault('f', p.proowner))) a "
                             "WHERE p.oid='private.default_privilege_probe_fn()'::regprocedure "
                             "AND a.grantee=0 AND a.privilege_type='EXECUTE');")
    assert table_public == "f"
    assert function_public == "f"
    sequence_public = db.one("SELECT EXISTS (SELECT 1 FROM pg_class c CROSS JOIN LATERAL "
                             "aclexplode(coalesce(c.relacl, acldefault('S', c.relowner))) a "
                             "WHERE c.oid='private.default_privilege_probe_id_seq'::regclass AND a.grantee=0);")
    assert sequence_public == "f"


def test_roles_script_is_idempotent(db):
    role_script = (ROOT / "schema" / "roles_v0.6.sql").read_text(encoding="utf-8")
    db.sql("SET ROLE polyrisk_owner;\n" + role_script)
    # La seconde application ne doit ni dupliquer les policies ni élargir les grants.
    db.sql("SET ROLE polyrisk_owner;\n" + role_script)
    db.fails(as_role("polyrisk_forecast_api", "SELECT * FROM private.forecast;"), "permission denied")
