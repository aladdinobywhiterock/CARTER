"""Non-régression de la migration 0063 : révocation des privilèges de colonnes hérités."""
from pathlib import Path

from conftest import ROOT
from tests.integration.test_roles import A1, A2, as_role

BATCH = "00000000-0000-0000-0000-00000000c063"
F1 = "00000000-0000-0000-0000-0000000000f1"
MIGRATION = (ROOT / "schema" / "migrations" / "0063_crowd_column_privilege_minimisation.sql").read_text(encoding="utf-8")


def test_0063_removes_legacy_table_and_column_grants_and_regrants_minimum(db):
    # Simule un déploiement historique avec droits directs ET droits colonne.
    db.sql("""
        GRANT SELECT, INSERT, UPDATE, DELETE ON private.subject, private.forecaster,
          private.forecast_batch, private.forecast_assignment, private.batch_anchor,
          private.forecast, private.forecast_score, private.forecaster_score_history
          TO polyrisk_forecast_api, polyrisk_batch_operator, polyrisk_scorer;
        GRANT SELECT (id, legal_basis, cipher_key_id) ON private.subject
          TO polyrisk_forecast_api, polyrisk_batch_operator, polyrisk_scorer;
        GRANT INSERT (legal_basis), UPDATE (cipher_key_id), REFERENCES (id) ON private.subject
          TO polyrisk_forecast_api, polyrisk_batch_operator, polyrisk_scorer;
        GRANT SELECT (id, subject_id, handle_cipher) ON private.forecaster
          TO polyrisk_forecast_api, polyrisk_batch_operator, polyrisk_scorer;
        GRANT INSERT (subject_id), UPDATE (handle_cipher) ON private.forecaster
          TO polyrisk_forecast_api, polyrisk_batch_operator, polyrisk_scorer;
        GRANT SELECT (p, thesis_cipher, falsifiers_cipher, payload_key_id) ON private.forecast
          TO polyrisk_forecast_api, polyrisk_batch_operator, polyrisk_scorer;
        GRANT INSERT (p), UPDATE (p) ON private.forecast
          TO polyrisk_forecast_api, polyrisk_batch_operator, polyrisk_scorer;
        GRANT INSERT (responded), UPDATE (responded) ON private.forecast_assignment
          TO polyrisk_forecast_api, polyrisk_batch_operator, polyrisk_scorer;
    """)

    db.sql("SET ROLE polyrisk_owner;\n" + MIGRATION)

    # Table-level access removed for sensitive tables.
    for role in ("polyrisk_forecast_api", "polyrisk_batch_operator", "polyrisk_scorer"):
        assert db.one(f"SELECT has_table_privilege('{role}','private.forecast','SELECT');") == "f"
        assert db.one(f"SELECT has_table_privilege('{role}','private.subject','SELECT');") == "f"
        assert db.one(f"SELECT has_table_privilege('{role}','private.forecaster','SELECT');") == "f"

    # Column grants, including INSERT/UPDATE grants, are removed—not just table ACLs.
    for role in ("polyrisk_forecast_api", "polyrisk_batch_operator", "polyrisk_scorer"):
        for table, column, privilege in (
            ("private.subject", "legal_basis", "SELECT"),
            ("private.subject", "legal_basis", "INSERT"),
            ("private.subject", "cipher_key_id", "UPDATE"),
            ("private.subject", "id", "REFERENCES"),
            ("private.forecaster", "handle_cipher", "SELECT"),
            ("private.forecaster", "subject_id", "INSERT"),
            ("private.forecaster", "handle_cipher", "UPDATE"),
            ("private.forecast_assignment", "responded", "INSERT"),
            ("private.forecast_assignment", "responded", "UPDATE"),
        ):
            assert db.one(
                f"SELECT has_column_privilege('{role}','{table}','{column}','{privilege}');"
            ) == "f"

    # Forecast scorer is limited to the exact scoring projection, with reveal RLS.
    assert db.one("SELECT has_column_privilege('polyrisk_scorer','private.forecast','p','SELECT');") == "t"
    assert db.one("SELECT has_column_privilege('polyrisk_scorer','private.forecast','thesis_cipher','SELECT');") == "f"
    assert db.one("SELECT has_column_privilege('polyrisk_scorer','private.forecast','falsifiers_cipher','SELECT');") == "f"
    assert db.one("SELECT has_column_privilege('polyrisk_scorer','private.forecast','payload_key_id','SELECT');") == "f"
    assert db.one("SELECT has_column_privilege('polyrisk_forecast_api','private.forecast','p','SELECT');") == "f"

    # The API keeps its own assignment read (RLS), but no subject/forecaster/anchor access.
    db.sql(as_role("polyrisk_batch_operator",
        f"INSERT INTO private.forecast_batch (id,closes_at) VALUES ('{BATCH}', clock_timestamp()+interval '30 seconds');"
        f"INSERT INTO private.forecast_assignment (batch_id,forecaster_id,market_id) VALUES ('{BATCH}','{F1}',1);"))
    assert db.one(as_role("polyrisk_forecast_api", "SELECT count(*) FROM private.forecast_assignment;", A1)) == "1"
    assert db.one(as_role("polyrisk_forecast_api", "SELECT count(*) FROM private.forecast_assignment;", A2)) == "0"
    db.fails(as_role("polyrisk_forecast_api", "SELECT * FROM private.forecast;", A1), "permission denied")
    db.fails(as_role("polyrisk_forecast_api", "SELECT * FROM private.subject;", A1), "permission denied")
    db.fails(as_role("polyrisk_forecast_api", "SELECT * FROM private.forecaster;", A1), "permission denied")
    db.fails(as_role("polyrisk_forecast_api", "SELECT * FROM private.batch_anchor;", A1), "permission denied")

    # The scorer cannot read the private identity material, even after an old broad grant.
    db.fails(as_role("polyrisk_scorer", "SELECT * FROM private.subject;"), "permission denied")
    db.fails(as_role("polyrisk_scorer", "SELECT handle_cipher FROM private.forecaster;"), "permission denied")
    db.fails(as_role("polyrisk_scorer", "SELECT thesis_cipher FROM private.forecast;"), "permission denied")


def test_0063_assignment_insert_cannot_forge_response_and_migration_is_repeatable(db):
    # Rejouer la migration doit rester sûr.
    db.sql("SET ROLE polyrisk_owner;\n" + MIGRATION)
    db.sql("SET ROLE polyrisk_owner;\n" + MIGRATION)

    # Le trigger écrase responded/responded_at sur une insertion, même si le propriétaire les fournit.
    db.sql(f"INSERT INTO private.forecast_batch (id,closes_at) VALUES ('{BATCH}',clock_timestamp()+interval '30 seconds');")
    db.sql(f"INSERT INTO private.forecast_assignment (batch_id,forecaster_id,market_id,responded,responded_at) "
           f"VALUES ('{BATCH}','{F1}',1,true,clock_timestamp());")
    assert db.one(f"SELECT responded=false AND responded_at IS NULL FROM private.forecast_assignment WHERE batch_id='{BATCH}';") == "t"


def test_0063_subject_authorization_requires_active_context_retention_and_live_key(db):
    # Sans contexte de sujet, le helper n'autorise jamais le forecaster.
    assert db.one(as_role("polyrisk_forecast_api",
        f"SELECT private.forecaster_is_current_subject('{F1}'::uuid) = false;")) == "t"

    # Avec le bon sujet, l'accès est autorisé tant que le consentement/rétention et la clé sont actifs.
    assert db.one(as_role("polyrisk_forecast_api",
        f"SELECT private.forecaster_is_current_subject('{F1}'::uuid);", A1)) == "t"

    # La fin de rétention suffit à révoquer l'accès, même si erased_at n'a pas encore été traité.
    db.sql(f"UPDATE private.subject SET retention_until=clock_timestamp()-interval '1 second' WHERE id='{A1}';")
    assert db.one(as_role("polyrisk_forecast_api",
        f"SELECT private.forecaster_is_current_subject('{F1}'::uuid) = false;", A1)) == "t"

    # Restaurer la durée puis marquer effacement + destruction de clé (contrainte all-or-nothing).
    db.sql(f"UPDATE private.subject SET retention_until=clock_timestamp()+interval '1 year', "
           f"erased_at=clock_timestamp(), key_destroyed_at=clock_timestamp(), erasure_reference='test-0063' "
           f"WHERE id='{A1}';")
    assert db.one(as_role("polyrisk_forecast_api",
        f"SELECT private.forecaster_is_current_subject('{F1}'::uuid) = false;", A1)) == "t"
