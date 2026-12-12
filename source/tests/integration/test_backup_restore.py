"""Sauvegarde/restauration et effacement de bout en bout (DB-09).

Deux propriétés sont vérifiées sur un vrai `pg_dump`/`pg_restore` :

1. Un aller-retour restitue le schéma, les gardes, les privilèges et la RLS : la base
   restaurée refuse les mêmes choses que l'originale.
2. La purge d'un sujet (`UPDATE` d'effacement puis `DELETE`) propage la suppression en
   cascade, détache le forecaster, et l'état obtenu reste intact après un nouvel
   aller-retour — c'est-à-dire qu'une sauvegarde prise après purge ne ressuscite rien.
"""
import uuid
from pathlib import Path

A1 = "00000000-0000-0000-0000-0000000000a1"
A2 = "00000000-0000-0000-0000-0000000000a2"
F1 = "00000000-0000-0000-0000-0000000000f1"


def empty_database(cluster, prefix="r_"):
    """Base vide (sans schéma) prête à recevoir un `pg_restore`."""
    name = prefix + uuid.uuid4().hex[:10]
    cluster.psql("postgres", f"CREATE DATABASE {name} TEMPLATE template0;")
    return name


def test_dump_restore_round_trip_preserves_schema_guards_and_privileges(db):
    rid = "00000000-0000-0000-0000-0000000000e1"
    db.sql(f"INSERT INTO private.position_snapshot (subject_id,outcome_id,observed_at,quantity) "
           f"VALUES ('{A1}',1,now(),10);"
           f"INSERT INTO private.risk_report (id,subject_id,as_of,horizon,formula_version,input_hash,"
           f"quality_status,results) VALUES ('{rid}','{A1}',now(),'resolution','v0.6','h','validated','{{}}');")

    backup = Path(db.cluster.dir) / "backup.dump"
    db.cluster.dump(db.name, backup)
    assert backup.stat().st_size > 0

    target = empty_database(db.cluster)
    db.cluster.restore(target, backup)
    restored = type(db)(db.cluster, target)

    # Les données sont là, exactement, et les extensions/objets du schéma aussi.
    assert restored.one("select count(*) from private.subject") == "2"
    assert restored.one("select quantity::text from private.position_snapshot") == "10.00000000"
    assert restored.one("select count(*) from private.risk_report") == "1"
    assert restored.one("select count(*) from pg_extension where extname in ('btree_gist','pgcrypto')") == "2"
    assert restored.one("select count(*) from private.subject") == db.one("select count(*) from private.subject")

    # Les gardes survivent à l'aller-retour : la base restaurée n'est pas plus permissive.
    restored.fails(f"DELETE FROM private.subject WHERE id='{A1}';", "suppression du sujet refusée")
    restored.fails("UPDATE private.position_snapshot SET quantity=1;", "immuable")
    restored.fails("UPDATE private.risk_report SET results='{}';", "immuable")

    # La RLS survit aussi : un sujet ne voit que ses lignes, et l'absence de GUC ne fuit rien.
    as_engine = ("SET ROLE polyrisk_engine; SET polyrisk.subject_id = '{s}'; "
                 "SELECT coalesce(sum(quantity),0)::numeric(28,8) FROM private.position_snapshot;")
    assert restored.one(as_engine.format(s=A1)) == "10.00000000"
    assert restored.one(as_engine.format(s=A2)) == "0.00000000"
    assert restored.one("SET ROLE polyrisk_engine; SELECT coalesce(sum(quantity),0)::numeric(28,8) "
                        "FROM private.position_snapshot;") == "0.00000000"

    # Le raccourci de privilège reste fermé : forecast_api ne lit toujours pas les prévisions.
    denied = restored.cluster.psql(target, "SET ROLE polyrisk_forecast_api; SELECT * FROM private.forecast;",
                                   check=False)
    assert denied.returncode != 0 and "permission denied" in denied.stderr


def test_subject_purge_cascades_and_detaches_the_forecaster(db):
    db.sql(f"INSERT INTO private.personal_source_snapshot (subject_id,platform,endpoint,api_version,content_hash,"
           f"payload_uri,payload_bytes,payload_key_id,request_hash,request_params_cipher,observed_at) "
           f"VALUES ('{A1}','polymarket','positions','v1',public.t_hash('p'),'mem://p',1,'ck1','h','\\x00',now());"
           f"INSERT INTO private.position_snapshot (subject_id,outcome_id,observed_at,quantity) "
           f"VALUES ('{A1}',1,now(),10);"
           f"INSERT INTO private.subject_wallet (subject_id,address_hmac,address_cipher,key_id,wallet_type,"
           f"derivation,confidence) VALUES ('{A1}','\\x01','\\x02','ck1','eoa','siwe_signer','verified');"
           f"INSERT INTO private.risk_report (id,subject_id,as_of,horizon,formula_version,input_hash,"
           f"quality_status,results) VALUES ('00000000-0000-0000-0000-0000000000e2','{A1}',now(),'resolution',"
           f"'v0.6','h','validated','{{}}');"
           f"INSERT INTO private.report_input (report_id,kind,ref_id) "
           f"VALUES ('00000000-0000-0000-0000-0000000000e2','market_snapshot','1');")

    # Avant effacement, la purge est refusée : aucune suppression accidentelle de données vivantes.
    db.fails(f"DELETE FROM private.subject WHERE id='{A1}';", "suppression du sujet refusée")

    db.sql(f"UPDATE private.subject SET erased_at=now(), key_destroyed_at=now(), erasure_reference='ticket-db09' "
           f"WHERE id='{A1}';")

    # Après effacement, les données personnelles restent tant qu'une purge n'est pas demandée…
    assert db.one("select count(*) from private.position_snapshot") == "1"

    db.sql(f"DELETE FROM private.subject WHERE id='{A1}';")

    # …et disparaissent intégralement en cascade, sans laisser de référence orpheline.
    for table in ("personal_source_snapshot", "position_snapshot", "subject_wallet",
                  "combo_position_snapshot", "platform_exposure_snapshot", "risk_report"):
        assert db.one(f"select count(*) from private.{table}") == "0", table
    # La provenance du rapport est supprimée en cascade avec lui, sans laisser de ligne orpheline.
    assert db.one("select count(*) from private.report_input") == "0"
    assert db.one(f"select subject_id is null from private.forecaster where id='{F1}'") == "t"
    assert db.one(f"select count(*) from private.subject where id='{A2}'") == "1"

    # Une prévision soumise avant purge reste scellée : le pipeline ne devient pas réécrivable.
    db.sql("SET ROLE tester;"
           "INSERT INTO private.forecast_batch (id,closes_at) VALUES "
           "('00000000-0000-0000-0000-00000000d009', clock_timestamp() + interval '30 seconds');"
           "INSERT INTO private.forecast_assignment (batch_id,forecaster_id,market_id) VALUES "
           "('00000000-0000-0000-0000-00000000d009','00000000-0000-0000-0000-0000000000f1',1);")
    # Le forecaster est dissocié : la soumission est désormais refusée, jamais silencieusement rattachée.
    denied = db.cluster.psql(
        db.name,
        "SET ROLE polyrisk_forecast_api; SET polyrisk.subject_id='00000000-0000-0000-0000-0000000000a1';"
        "SELECT * FROM private.submit_forecast('00000000-0000-0000-0000-00000000d009',"
        "'00000000-0000-0000-0000-0000000000f1',1,0.6,0.39,1,'\\x01','\\x02','ck1',NULL);",
        check=False)
    assert denied.returncode != 0 and "forecaster non autorisé" in denied.stderr


def test_backup_taken_after_a_purge_does_not_resurrect_the_subject(db):
    db.sql(f"INSERT INTO private.position_snapshot (subject_id,outcome_id,observed_at,quantity) "
           f"VALUES ('{A1}',1,now(),10),('{A2}',3,now(),20);")
    db.sql(f"UPDATE private.subject SET erased_at=now(), key_destroyed_at=now(), erasure_reference='ticket-db09' "
           f"WHERE id='{A1}';"
           f"DELETE FROM private.subject WHERE id='{A1}';")

    backup = Path(db.cluster.dir) / "post_purge.dump"
    db.cluster.dump(db.name, backup)
    target = empty_database(db.cluster)
    db.cluster.restore(target, backup)
    restored = type(db)(db.cluster, target)

    # La sauvegarde post-purge ne contient plus le sujet purgé : restaurer ne le fait pas revenir.
    assert restored.one("select count(*) from private.subject") == "1"
    assert restored.one(f"select count(*) from private.subject where id='{A1}'") == "0"
    assert restored.one("select count(*) from private.position_snapshot") == "1"
    assert restored.one(f"select coalesce(sum(quantity),0)::text from private.position_snapshot "
                        f"where subject_id='{A2}'") == "20.00000000"
    # L'audit de l'effacement disparaît avec le sujet : plus aucune trace de la personne.
    assert restored.one("select count(*) from private.forecaster where subject_id is not null") == "0"
