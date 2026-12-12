"""Non-régression de la migration 0062 sur une base v0.6 déjà initialisée."""
from pathlib import Path

from conftest import ROOT
from tests.integration.test_roles import A1, A2, as_role

B1 = "00000000-0000-0000-0000-00000000b001"
F1 = "00000000-0000-0000-0000-0000000000f1"

MIGRATION = (ROOT / "schema" / "migrations" / "0062_crowd_access_and_assignment_integrity.sql").read_text(encoding="utf-8")


def test_0062_revokes_legacy_crowd_grants_and_restores_least_privilege(db):
    # Simule les anciens grants trop larges laissés par une installation v0.6 antérieure.
    db.sql("GRANT SELECT, INSERT, UPDATE, DELETE ON private.forecast_batch, private.forecast_assignment, "
           "private.forecast, private.batch_anchor TO polyrisk_forecast_api; "
           "GRANT SELECT, INSERT, UPDATE, DELETE ON private.forecast_batch, private.forecast_assignment, "
           "private.forecast, private.batch_anchor, private.forecast_score, private.forecaster_score_history "
           "TO polyrisk_batch_operator, polyrisk_scorer; "
           "GRANT SELECT (responded, assigned_at) ON private.forecast_assignment TO polyrisk_batch_operator; "
           "GRANT INSERT (responded), UPDATE (responded) ON private.forecast_assignment TO polyrisk_batch_operator; "
           "GRANT SELECT (p, thesis_cipher) ON private.forecast TO polyrisk_forecast_api, polyrisk_batch_operator, polyrisk_scorer; "
           "GRANT SELECT ON private.forecaster, private.subject TO polyrisk_scorer; "
           "GRANT SELECT (subject_id,handle_cipher) ON private.forecaster TO polyrisk_scorer; "
           "GRANT SELECT (cipher_key_id,erased_at) ON private.subject TO polyrisk_scorer;")
    db.sql("SET ROLE polyrisk_owner;\n" + MIGRATION)

    db.fails(as_role("polyrisk_forecast_api", "SELECT * FROM private.forecast;"), "permission denied")
    db.fails(as_role("polyrisk_forecast_api", "INSERT INTO private.forecast (batch_id,forecaster_id,market_id,p,p_market,p_market_snapshot_id,thesis_cipher,falsifiers_cipher,payload_key_id,receipt_hash) "
                     f"VALUES ('{B1}','{F1}',1,0.6,0.39,1,'\\x01','\\x02','ck1',repeat('0',64));", A1), "permission denied")
    assert db.one("SELECT has_function_privilege('polyrisk_forecast_api', "
                  "'private.submit_forecast(uuid,uuid,bigint,numeric,numeric,bigint,bytea,bytea,text,bigint)', 'EXECUTE');") == "t"
    db.fails(as_role("polyrisk_forecast_api", "SELECT * FROM private.batch_anchor;", A1), "permission denied")
    db.fails(as_role("polyrisk_forecast_api", "SELECT * FROM private.forecaster;", A1), "permission denied")
    db.fails(as_role("polyrisk_forecast_api", "SELECT * FROM private.subject;", A1), "permission denied")
    # Révoque aussi les anciens droits colonne, que REVOKE ALL table ne supprime pas.
    db.fails(as_role("polyrisk_forecast_api", "SELECT p FROM private.forecast;", A1), "permission denied")
    db.fails(as_role("polyrisk_batch_operator", "SELECT p FROM private.forecast;"), "permission denied")
    db.fails(as_role("polyrisk_batch_operator", "UPDATE private.forecast_assignment SET responded=true;"), "permission denied")
    db.fails(as_role("polyrisk_batch_operator", "INSERT INTO private.forecast_assignment (batch_id,forecaster_id,market_id,responded) "
                     f"VALUES ('{B1}','{F1}',1,true);"), "permission denied")
    db.fails(as_role("polyrisk_batch_operator", "DELETE FROM private.forecast_batch;"), "permission denied")
    db.fails(as_role("polyrisk_scorer", "UPDATE private.forecast SET p=0.2;"), "permission denied")
    db.fails(as_role("polyrisk_scorer", "DELETE FROM private.forecast;"), "permission denied")
    db.fails(as_role("polyrisk_scorer", "SELECT thesis_cipher FROM private.forecast;"), "permission denied")
    db.fails(as_role("polyrisk_scorer", "SELECT * FROM private.forecast;"), "permission denied")
    assert db.one("SELECT has_column_privilege('polyrisk_scorer','private.forecast','p','SELECT');") == "t"
    assert db.one("SELECT has_column_privilege('polyrisk_scorer','private.forecast','thesis_cipher','SELECT');") == "f"
    assert db.one("SELECT has_column_privilege('polyrisk_batch_operator','private.forecast_assignment','nonresponse_code','UPDATE');") == "t"
    assert db.one("SELECT has_column_privilege('polyrisk_batch_operator','private.forecast_assignment','responded','UPDATE');") == "f"
    assert db.one("SELECT has_column_privilege('polyrisk_batch_operator','private.forecast_assignment','batch_id','INSERT');") == "t"
    assert db.one("SELECT has_column_privilege('polyrisk_batch_operator','private.forecast_assignment','responded','INSERT');") == "f"
    assert db.one(as_role("polyrisk_scorer", "SELECT count(id) FROM private.forecaster;")) == "1"
    db.fails(as_role("polyrisk_scorer", "SELECT subject_id FROM private.forecaster;"), "permission denied")
    db.fails(as_role("polyrisk_scorer", "SELECT handle_cipher FROM private.forecaster;"), "permission denied")
    db.fails(as_role("polyrisk_scorer", "SELECT cipher_key_id FROM private.subject;"), "permission denied")
    db.fails(as_role("polyrisk_forecast_api", "SELECT legal_basis FROM private.subject;"), "permission denied")
    db.fails(as_role("polyrisk_batch_operator", "SELECT consent_at FROM private.subject;"), "permission denied")
    db.fails(as_role("polyrisk_forecast_api", "SELECT brier FROM private.forecast_score;"), "permission denied")
    db.fails(as_role("polyrisk_batch_operator", "SELECT brier FROM private.forecaster_score_history;"), "permission denied")
    # L'API peut lire uniquement les assignations du sujet authentifié, pas la table globale.
    db.sql(as_role("polyrisk_batch_operator",
        f"INSERT INTO private.forecast_batch (id,closes_at) VALUES ('{B1}', clock_timestamp() + interval '30 seconds');"
        f"INSERT INTO private.forecast_assignment (batch_id,forecaster_id,market_id) VALUES ('{B1}','{F1}',1);"))
    assert db.one(as_role("polyrisk_forecast_api", "SELECT count(*) FROM private.forecast_assignment;", A1)) == "1"
    assert db.one(as_role("polyrisk_forecast_api", "SELECT count(*) FROM private.forecast_assignment;", A2)) == "0"
    db.fails(as_role("polyrisk_forecast_api", "INSERT INTO private.forecast_assignment (batch_id,forecaster_id,market_id) "
                     f"VALUES ('{B1}','{F1}',1);", A1), "permission denied")
    # Seules les métadonnées du lot restent lisibles ; l'API ne peut pas changer son cycle de vie.
    assert db.one(as_role("polyrisk_forecast_api", "SELECT count(*) FROM private.forecast_batch;")) == "1"
    db.fails(as_role("polyrisk_forecast_api", "INSERT INTO private.forecast_batch (closes_at) "
                     "VALUES (clock_timestamp() + interval '1 hour');"), "permission denied")


def test_0062_restores_assignment_check_and_clears_nonresponse_on_submission(db):
    # Simule le schéma historique avant le CHECK v0.6.2.
    db.sql("ALTER TABLE private.forecast_assignment DROP CONSTRAINT forecast_assignment_responded_no_nonresponse;")
    db.sql("SET ROLE polyrisk_owner;\n" + MIGRATION)

    db.sql(f"INSERT INTO private.forecast_batch (id,closes_at) VALUES ('{B1}', clock_timestamp() + interval '30 seconds');"
           f"INSERT INTO private.forecast_assignment (batch_id,forecaster_id,market_id) "
           f"VALUES ('{B1}','{F1}',1);"
           f"UPDATE private.forecast_assignment SET nonresponse_code='declined' WHERE batch_id='{B1}';"
           + ("INSERT INTO private.forecast (batch_id,forecaster_id,market_id,p,p_market,p_market_snapshot_id,thesis_cipher,"
              "falsifiers_cipher,payload_key_id,receipt_hash) "
              f"VALUES ('{B1}','{F1}',1,0.65,0.39,1,'\\x0a0b','\\x0c0d','ck1',repeat('0',64));"))
    assert db.one(f"SELECT responded AND responded_at IS NOT NULL AND nonresponse_code IS NULL "
                  f"FROM private.forecast_assignment WHERE batch_id='{B1}';") == "t"
    db.fails(f"UPDATE private.forecast_assignment SET nonresponse_code='declined' WHERE batch_id='{B1}';",
             "check constraint")


def test_0062_is_idempotent(db):
    db.sql("SET ROLE polyrisk_owner;\n" + MIGRATION)
    db.sql("SET ROLE polyrisk_owner;\n" + MIGRATION)
    # The invariant and the narrow grants remain in place after replay.
    db.fails(as_role("polyrisk_forecast_api", "SELECT * FROM private.forecast;"), "permission denied")
