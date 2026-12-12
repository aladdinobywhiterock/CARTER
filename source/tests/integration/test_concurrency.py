"""Concurrence multi-session : les invariants doivent tenir sous exécution parallèle réelle.

Ces tests lancent plusieurs sessions PostgreSQL distinctes (processus `psql` séparés) et
vérifient que les verrous `FOR UPDATE`, les contraintes et la RLS produisent un résultat
déterministe : jamais deux réponses pour une assignation, jamais de prévision scellée après
la clôture, jamais de fuite entre sujets.

Le harnais ne peut pas s'appuyer sur des barrières internes au serveur : chaque session est
décalée par un `pg_sleep` volontaire, ce qui suffit à provoquer le recouvrement des
transactions sur des lots courts.
"""
import time

import pytest

A1 = "00000000-0000-0000-0000-0000000000a1"
A2 = "00000000-0000-0000-0000-0000000000a2"
F1 = "00000000-0000-0000-0000-0000000000f1"


def batch(batch_id, closes_in="4 seconds", assignments=(1,)):
    rows = ", ".join(f"('{batch_id}','{F1}',{market})" for market in assignments)
    return (f"INSERT INTO private.forecast_batch (id,closes_at) "
            f"VALUES ('{batch_id}', clock_timestamp() + interval '{closes_in}');"
            f"INSERT INTO private.forecast_assignment (batch_id,forecaster_id,market_id) VALUES {rows};")


def forecast(batch_id, market=1, p="0.65", p_market="0.39", snapshot=1, key="ck1"):
    return ("INSERT INTO private.forecast (batch_id,forecaster_id,market_id,p,p_market,p_market_snapshot_id,"
            "thesis_cipher,falsifiers_cipher,payload_key_id,receipt_hash) "
            f"VALUES ('{batch_id}','{F1}',{market},{p},{p_market},{snapshot},'\\x0a0b','\\x0c0d','{key}',repeat('0',64));")


def submit(batch_id, subject=A1, market=1):
    return ("SET ROLE polyrisk_forecast_api;"
            f" SET polyrisk.subject_id = '{subject}';"
            " SELECT * FROM private.submit_forecast("
            f"'{batch_id}','{F1}',{market},0.6,0.39,1,'\\x01','\\x02','ck1',NULL);")


def test_two_simultaneous_submissions_for_one_assignment_produce_exactly_one_forecast(db):
    batch_id = "00000000-0000-0000-0000-00000000c001"
    db.sql("SET ROLE tester;" + batch(batch_id))

    # La session A garde le verrou de ligne d'assignation pendant 1,5 s ; la session B
    # démarre pendant ce temps et doit attendre, puis constater `responded = true`.
    first = db.cluster.spawn(db.name, submit(batch_id) + " SELECT pg_sleep(1.5);")
    time.sleep(0.4)
    second = db.cluster.spawn(db.name, submit(batch_id))
    a, b = first.wait(), second.wait()

    assert a.returncode == 0, a.stderr
    assert b.returncode != 0, "la seconde soumission simultanée aurait dû être refusée"
    assert "déjà répondue" in b.stderr.lower()
    assert db.one("select count(*) from private.forecast") == "1"
    assert db.one("select responded from private.forecast_assignment") == "t"


def test_concurrent_nonresponse_and_forecast_serialise_without_violating_the_invariant(db):
    """Une non-réponse enregistrée puis une prévision scellée : la prévision gagne, le code
    de non-réponse est effacé, et la contrainte `responded <=> nonresponse_code IS NULL`
    reste vraie. La base doit sérialiser les deux sessions, jamais les laisser se croiser.
    """
    batch_id = "00000000-0000-0000-0000-00000000c002"
    db.sql("SET ROLE tester;" + batch(batch_id))

    nonresponse = ("SET ROLE polyrisk_batch_operator;"
                   " BEGIN;"
                   " UPDATE private.forecast_assignment SET nonresponse_code='declined';"
                   " SELECT pg_sleep(1.2);"
                   " COMMIT;")
    first = db.cluster.spawn(db.name, nonresponse)
    time.sleep(0.4)
    second = db.cluster.spawn(db.name, submit(batch_id))
    a, b = first.wait(), second.wait()

    assert a.returncode == 0, a.stderr
    assert b.returncode == 0, b.stderr
    assert db.one("select count(*) from private.forecast") == "1"
    assert db.one("select responded and nonresponse_code is null from private.forecast_assignment") == "t"
    # Aucun état intermédiaire n'a pu être commité en contradiction avec la contrainte.
    assert db.one("select count(*) from private.forecast_assignment "
                  "where responded and nonresponse_code is not null") == "0"


def test_nonresponse_committed_before_the_deadline_survives_an_absent_submission(db):
    """Contrôle négatif du test précédent : sans prévision, la non-réponse reste en place."""
    batch_id = "00000000-0000-0000-0000-00000000c004"
    db.sql("SET ROLE tester;" + batch(batch_id, closes_in="30 seconds"))
    db.sql("SET ROLE polyrisk_batch_operator;"
           " UPDATE private.forecast_assignment SET nonresponse_code='declined';")
    assert db.one("select responded or nonresponse_code is not null from private.forecast_assignment") == "t"
    assert db.one("select responded from private.forecast_assignment") == "f"


@pytest.mark.parametrize("submission_delay, closure_delay", [(0.2, 2.1), (0.6, 2.1), (1.8, 2.1)])
def test_submission_and_closure_race_never_seals_a_forecast_after_closing(db, submission_delay, closure_delay):
    batch_id = "00000000-0000-0000-0000-00000000c0" + str(int(submission_delay * 10)).zfill(2)
    db.sql("SET ROLE tester;" + batch(batch_id, closes_in="2 seconds"))

    submitter = db.cluster.spawn(db.name, f"SELECT pg_sleep({submission_delay});" + submit(batch_id))
    closer = db.cluster.spawn(db.name, f"SELECT pg_sleep({closure_delay});"
                               " SET ROLE polyrisk_batch_operator;"
                               f" UPDATE private.forecast_batch SET state='closed' WHERE id='{batch_id}';")
    a, b = submitter.wait(), closer.wait()

    assert b.returncode == 0, b.stderr
    # Soit la prévision est arrivée à temps et le lot la contient, soit elle a été refusée
    # pour dépassement. Dans les deux cas l'horodatage serveur ne peut pas la placer après
    # la clôture.
    assert db.one("select count(*) from private.forecast f join private.forecast_batch b on b.id = f.batch_id "
                  "where b.closed_at is not null and f.submitted_at > b.closed_at") == "0"
    if a.returncode == 0:
        assert db.one("select count(*) from private.forecast") == "1"
        assert db.one("select f.submitted_at <= b.closed_at from private.forecast f "
                      "join private.forecast_batch b on b.id = f.batch_id") == "t"
    else:
        assert "hors délai" in a.stderr.lower()
        assert db.one("select count(*) from private.forecast") == "0"


def test_concurrent_anchors_cannot_be_duplicated(db):
    batch_id = "00000000-0000-0000-0000-00000000c003"
    db.sql("SET ROLE tester;" + batch(batch_id, closes_in="1 second"))
    db.sql("SELECT pg_sleep(1.1);"
           f" UPDATE private.forecast_batch SET state='closed' WHERE id='{batch_id}';")

    anchor = ("SET ROLE polyrisk_batch_operator;"
              " BEGIN;"
              f" INSERT INTO private.batch_anchor (batch_id,merkle_root,leaf_count,tree_version,provider,anchor_ref,anchored_at)"
              f" VALUES ('{batch_id}',repeat('a',64),1,'t1','test','ref',now());"
              " SELECT pg_sleep(1.0);"
              " COMMIT;")
    first = db.cluster.spawn(db.name, anchor)
    time.sleep(0.3)
    second = db.cluster.spawn(db.name, anchor)
    a, b = first.wait(), second.wait()

    assert a.returncode == 0, a.stderr
    assert b.returncode != 0, "un second ancrage pour le même lot aurait dû échouer"
    assert "batch_anchor_pkey" in b.stderr or "duplicate key" in b.stderr.lower()
    assert db.one("select count(*) from private.batch_anchor") == "1"


def test_rls_isolates_parallel_sessions_by_subject(db):
    db.sql("SET ROLE tester;"
           "INSERT INTO private.position_snapshot (subject_id,outcome_id,observed_at,quantity) VALUES "
           f"('{A1}',1,now(),10),('{A2}',3,now(),20);")

    sessions = [db.cluster.spawn(db.name, "SET ROLE polyrisk_engine;"
                                 f" SET polyrisk.subject_id = '{subject}';"
                                 " SELECT coalesce(sum(quantity),0) FROM private.position_snapshot;")
                for subject in (A1, A2) * 3]
    results = [session.wait() for session in sessions]

    for index, result in enumerate(results):
        assert result.returncode == 0, result.stderr
        expected = "10.00000000" if [A1, A2][index % 2] == A1 else "20.00000000"
        assert result.stdout.strip() == expected