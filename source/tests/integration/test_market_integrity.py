"""Intégrité du schéma market.* : append-only, versions temporelles, hash, plateformes, contraintes logiques."""
import pytest

APPEND_ONLY = [
    ("market.source_content", "payload_bytes = 1"),
    ("market.source_observation", "api_version = 'x'"),
    ("market.outcome", "token_id = 'x'"),
    ("market.quote_snapshot", "bid = 0.1"),
    ("market.effective_rules", "rules_text = 'x'"),
    ("market.compute_env", "code_commit = 'x'"),
]


@pytest.mark.parametrize("table, assignment", APPEND_ONLY)
def test_update_and_delete_are_rejected(db, table, assignment):
    db.fails(f"UPDATE {table} SET {assignment};", "append-only")
    db.fails(f"DELETE FROM {table};", "append-only")


@pytest.mark.parametrize("table", [t for t, _ in APPEND_ONLY])
def test_truncate_is_rejected(db, table):
    """v0.6 F-s01 : v0.5 n'avait que des triggers ligne ; TRUNCATE les contournait."""
    db.fails(f"TRUNCATE {table} CASCADE;", "append-only")


def test_truncate_of_private_and_forecast_tables_is_rejected(db):
    for table in ("private.forecast", "private.forecast_score", "private.batch_anchor",
                  "market.settlement_event", "market.price_tick", "market.book_snapshot"):
        db.fails(f"TRUNCATE {table} CASCADE;", "")


# --- Règles : fenêtres de validité et clôture -----------------------------------------
def _rules_insert(market, kind, text, valid_from, snapshot=1):
    return (f"INSERT INTO market.rules_version (market_id, kind, rules_text, rules_text_nfkc, rules_hash, snapshot_id, valid_from) "
            f"VALUES ({market}, '{kind}', '{text}', '{text}', public.t_hash('{text}'), {snapshot}, '{valid_from}');")


def test_overlapping_replacing_rules_are_rejected_but_additional_context_may_overlap(db):
    db.fails(_rules_insert(1, "amendment", "R1b", "2026-03-01 00:00+00"), "rules_replacing_versions_no_overlap")
    db.sql(_rules_insert(1, "additional_context", "ctx", "2026-03-01 00:00+00"))
    assert db.one("select count(*) from market.rules_version where market_id=1") == "2"


def test_rules_close_once_and_content_is_immutable(db):
    db.sql("UPDATE market.rules_version SET valid_to='2026-07-01 00:00+00' WHERE id=1;")
    assert db.one("select count(*) from market.rules_version_close_event") == "1"
    db.fails("UPDATE market.rules_version_close_event SET closed_by='x';", "append-only")
    db.fails("UPDATE market.rules_version SET valid_to='2026-08-01 00:00+00' WHERE id=1;", "immuable")
    db.fails("UPDATE market.rules_version SET rules_text='x' WHERE id=2;", "immuable")
    db.fails("DELETE FROM market.rules_version WHERE id=2;", "append-only")


def test_rules_close_refused_if_effective_rules_published_after(db):
    db.fails("UPDATE market.rules_version SET valid_to='2026-05-01 00:00+00' WHERE id=1;", "effective_rules publiées")


def test_rules_hash_must_be_sha256_of_nfkc_text(db):
    db.fails("INSERT INTO market.rules_version (market_id, kind, rules_text, rules_text_nfkc, rules_hash, snapshot_id, valid_from) "
             "VALUES (2,'additional_context','a','a',repeat('0',64),1,'2026-03-01 00:00+00');", "rules_hash")


def test_effective_rules_are_recomputed_by_the_database(db):
    base = ("INSERT INTO market.effective_rules (market_id, as_of, rules_text, rules_hash, component_version_ids) VALUES ")
    db.fails(base + "(1,'2026-07-01 00:00+00','[original] FAUX',public.t_hash('[original] FAUX'),ARRAY[1]);", "concaténation canonique")
    db.fails(base + "(1,'2026-07-01 00:00+00','[original] R1',repeat('0',64),ARRAY[1]);", "rules_hash incorrect")
    db.fails(base + "(1,'2026-07-01 00:00+00','[original] R1',public.t_hash('[original] R1'),ARRAY[2]);", "component_version_ids")
    db.fails(base + "(1,'2025-01-01 00:00+00','[original] R1',public.t_hash('[original] R1'),ARRAY[1]);", "aucune règle effective")
    db.sql(base + "(1,'2026-07-01 00:00+00','[original] R1',public.t_hash('[original] R1'),ARRAY[1]);")


# --- Conditions économiques ---------------------------------------------------------
def test_terms_hash_and_no_overlap(db):
    ins = ("INSERT INTO market.market_terms_version (market_id, valid_from, tick_size, fee_rate, fee_category, collateral_unit, "
           "contract_set, p_basis, source_observation_id, terms_hash) VALUES ")
    h = "public.t_terms_hash(1,'2026-07-01 00:00+00',0.01,0.05,'politics','pUSD','main','mid')"
    db.fails(ins + "(1,'2026-07-01 00:00+00',0.01,0.05,'politics','pUSD','main','mid',1," + h + ");", "market_terms_no_overlap")
    db.fails(ins + "(1,'2025-01-01 00:00+00',0.01,0.05,'politics','pUSD','main','mid',1,repeat('0',64));", "terms_hash incorrect")
    db.sql("UPDATE market.market_terms_version SET valid_to='2026-07-01 00:00+00' WHERE market_id=1;")
    db.sql(ins + "(1,'2026-07-01 00:00+00',0.01,0.05,'politics','pUSD','main','mid',1," + h + ");")
    db.fails("UPDATE market.market_terms_version SET fee_rate=0 WHERE market_id=1 AND valid_to IS NULL;", "immuables")


# --- Cohérence de plateforme -------------------------------------------------------
def test_sources_from_another_platform_are_rejected_everywhere(db):
    db.fails("UPDATE market.market SET source_observation_id=2 WHERE id=1;", "autre plateforme")
    db.fails(_rules_insert(2, "additional_context", "x", "2026-03-01 00:00+00", snapshot=2), "plateforme")
    db.fails("INSERT INTO market.quote_snapshot (market_id,outcome_id,source_observation_id,observed_at,quality) "
             "VALUES (1,1,2,'2026-06-03 00:00+00','ok');", "plateforme")
    db.fails("INSERT INTO market.quote_snapshot (market_id,outcome_id,source_observation_id,observed_at,quality) "
             "VALUES (1,3,1,'2026-06-03 00:00+00','ok');", "incohérents")
    db.fails("INSERT INTO market.book_snapshot (outcome_id,observed_at,source_observation_id,bids,asks,quality) "
             "VALUES (1,'2026-06-03 00:00+00',2,'[]','[]','empty');", "autre plateforme")
    db.fails("INSERT INTO market.price_tick (outcome_id,source_observation_id,observed_at,quality) "
             "VALUES (1,2,'2026-06-03 00:00+00','empty');", "autre plateforme")
    db.fails("INSERT INTO market.platform_risk_snapshot (platform,contract_set,collateral_unit,source_observation_id,observed_at) "
             "VALUES ('polymarket','main','pUSD',2,now());", "autre plateforme")
    db.fails("INSERT INTO market.settlement_event (outcome_id,payout,stage,effective_at,source_observation_id) "
             "VALUES (1,1,'proposed',now(),2);", "autre plateforme")
    db.fails("UPDATE market.event_platform_ref SET source_observation_id=2 WHERE event_id=1;", "autre plateforme")


def _new_market(code, outcomes):
    rows = ",".join(f"((SELECT id FROM market.market WHERE platform_market_id='{code}'),'{code}{t}',{side})"
                    for t, side in outcomes)
    return ("BEGIN; INSERT INTO market.market (event_id,platform,platform_market_id,question,status) "
            f"VALUES (1,'polymarket','{code}','Q','open'); "
            f"INSERT INTO market.outcome (market_id,token_id,side) VALUES {rows}; COMMIT;")


def test_binary_market_requires_exactly_yes_and_no(db):
    db.fails(_new_market("M9", [("y", 1)]), "exactement un outcome")
    db.sql(_new_market("M8", [("y", 1), ("n", -1)]))


# --- Paramètres de requête sensibles ---------------------------------------------------
def _obs(params):
    return ("INSERT INTO market.source_observation (platform,endpoint,api_version,content_hash,request_hash,request_params,observed_at) "
            f"VALUES ('polymarket','e','v',public.t_hash('c1'),'rp{abs(hash(params))}', '{params}'::jsonb, now());")


@pytest.mark.parametrize("params", ['{"wallet":"x"}', '{"a":{"user":"x"}}', '{"a":[{"Email":"x"}]}', '{"proxyWalletAddress":1}'])
def test_sensitive_keys_are_rejected(db, params):
    db.fails(_obs(params), "request_params_check")


@pytest.mark.parametrize("params", ['{"limit":10,"market":"abc"}', '{"token_id":"123"}', '{"condition_id":"0x' + "a" * 64 + '"}'])
def test_public_parameters_are_accepted(db, params):
    """v0.6 F-s02 : `token_id` (public sur CLOB) était refusé par la regex « token »."""
    db.sql(_obs(params))


@pytest.mark.parametrize("params", ['{"q":"0x' + "ab" * 20 + '"}', '{"q":"alice@example.org"}', '{"filters":["0x' + "AB" * 20 + '"]}'])
def test_addresses_and_emails_hidden_in_values_are_rejected(db, params):
    """v0.6 F-s02 : une adresse placée dans une valeur passait (le contrôle ne lisait que les clés)."""
    db.fails(_obs(params), "request_params_check")


# --- Cotations ---------------------------------------------------------------------
def test_crossed_quote_must_be_labelled_crossed(db):
    """v0.6 F-s05 : bid > ask étiqueté `ok` était accepté."""
    ins = ("INSERT INTO market.quote_snapshot (market_id,outcome_id,source_observation_id,observed_at,bid,ask,quality) "
           "VALUES (1,1,1,'2026-06-03 00:00+00',0.6,0.4,'{}');")
    db.fails(ins.format("ok"), "quote_snapshot")
    db.sql(ins.format("crossed"))


def test_book_levels_must_be_json_arrays(db):
    """v0.6 F-s06 : bids/asks n'étaient pas contrôlés (un objet ou un scalaire passait)."""
    ins = ("INSERT INTO market.book_snapshot (outcome_id,observed_at,source_observation_id,bids,asks,quality) "
           "VALUES (1,'2026-06-03 00:00+00',1,'{}','[]','ok');")
    db.fails(ins.format("{\"a\":1}"), "book_snapshot")
    db.sql(ins.format("[[0.4,10]]"))


# --- Règlements ---------------------------------------------------------------------
def _settle(pairs):
    values = ",".join(f"({o},{p},'{st}','2026-09-01 00:00+00',1)" for o, p, st in pairs)
    return ("BEGIN; INSERT INTO market.settlement_event (outcome_id,payout,stage,effective_at,source_observation_id) VALUES "
            + values + "; COMMIT;")


def test_settlement_must_be_complementary(db):
    db.fails(_settle([(1, 1, "final")]), "sans règlement complémentaire")
    db.fails(_settle([(1, 1, "final"), (2, 1, "final")]), "non complémentaire")
    db.sql(_settle([(3, 0.5, "voided"), (4, 0.5, "voided")]))
    db.sql(_settle([(1, 1, "final"), (2, 0, "final")]))
    assert db.one("select payout from market.settlement_current where outcome_id=1") == "1.0000000000"
    db.fails("DELETE FROM market.settlement_event;", "append-only")


def test_non_terminal_stages_do_not_need_a_complement(db):
    db.sql("INSERT INTO market.settlement_event (outcome_id,payout,stage,effective_at,source_observation_id) "
           "VALUES (1,1,'proposed','2026-09-01 00:00+00',1);")


# --- Contraintes logiques --------------------------------------------------------------
def _constraint(kind, markets, status="unvalidated", confirm=True):
    members = ",".join(f"(currval(pg_get_serial_sequence('market.logical_constraint','id')),{i + 1},{m},{m})"
                       for i, m in enumerate(markets))
    reviewed = ", reviewed_by" if status == "confirmed" else ""
    reviewed_v = ", 'alice'" if status == "confirmed" else ""
    sql = ("BEGIN; INSERT INTO market.logical_constraint (kind,status,evidence" + reviewed + ") "
           f"VALUES ('{kind}','unvalidated','preuve'" + reviewed_v.replace(", 'alice'", "") + ");")
    sql = ("BEGIN; INSERT INTO market.logical_constraint (kind,status,evidence) "
           f"VALUES ('{kind}','unvalidated','preuve'); "
           "INSERT INTO market.logical_constraint_member (constraint_id,position_no,market_id,rules_version_id) VALUES " + members + ";")
    if confirm:
        sql += " UPDATE market.logical_constraint SET status='confirmed', reviewed_by='alice' WHERE id=currval(pg_get_serial_sequence('market.logical_constraint','id'));"
    return sql + " COMMIT;"


def test_exactly_one_must_cover_the_whole_event_and_know_exhaustiveness(db):
    db.fails(_constraint("exactly_one", [1, 2]), "doit couvrir tous les marchés")
    db.sql(_constraint("exactly_one", [1, 2, 3]))
    assert db.one("select status from market.logical_constraint") == "confirmed"
    db.fails(_constraint("exactly_one", [4]), "exhaustivité du groupe inconnue")


def test_binary_constraints_need_two_members(db):
    db.fails(_constraint("implies", [1, 2, 3], confirm=False), "exactement 2 membres")
    db.sql(_constraint("implies", [1, 2]))
    db.sql(_constraint("at_most_one", [1, 2, 3]))


def test_status_changes_are_audited_and_event_log_is_append_only(db):
    db.sql(_constraint("implies", [1, 2]))
    assert db.one("select string_agg(coalesce(old_status,'-')||'>'||new_status, ',' order by id) "
                  "from market.logical_constraint_status_event") == "->unvalidated,unvalidated>confirmed"
    db.fails("DELETE FROM market.logical_constraint_status_event;", "append-only")


def test_member_change_or_new_rules_invalidate_a_confirmed_constraint(db):
    db.sql(_constraint("exactly_one", [1, 2, 3]))
    db.sql("UPDATE market.rules_version SET valid_to='2026-07-01 00:00+00' WHERE id=1;")
    db.sql(_rules_insert(1, "amendment", "R1-bis", "2026-07-01 00:00+00"))
    assert db.one("select status from market.logical_constraint") == "invalidated"
    assert "revalidation humaine" in db.one("select invalidation_reason from market.logical_constraint")


def test_adding_a_market_to_a_confirmed_exactly_one_event_fails_at_commit(db):
    db.sql(_constraint("exactly_one", [1, 2, 3]))
    db.fails(_new_market("M7", [("y", 1), ("n", -1)]), "doit couvrir tous les marchés")


def test_f_s03_confirmed_constraint_meaning_cannot_change_silently(db):
    """v0.6 F-s03 : `kind` ou `evidence` d'une contrainte confirmée pouvaient être modifiés sans nouvelle revue."""
    db.sql(_constraint("at_most_one", [1, 2, 3]))
    db.fails("UPDATE market.logical_constraint SET kind='at_least_one';", "contrainte confirmée")
    db.fails("UPDATE market.logical_constraint SET evidence='autre';", "contrainte confirmée")
    db.sql("UPDATE market.logical_constraint SET status='invalidated', invalidation_reason='revue' WHERE kind='at_most_one';")


def test_f_s04_combo_legs_must_share_the_combo_platform_and_exist(db):
    """v0.6 F-s04 : un combo polymarket pouvait contenir une issue kalshi, ou n'avoir aucune jambe."""
    db.fails("BEGIN; INSERT INTO market.combo (platform,platform_combo_id,observed_at,payoff_rule) VALUES ('polymarket','C1',now(),'all_or_nothing'); "
             "INSERT INTO market.combo_leg (combo_id,outcome_id) VALUES (1,1),(1,7); COMMIT;", "plateforme")
    db.fails("BEGIN; INSERT INTO market.combo (platform,platform_combo_id,observed_at,payoff_rule) VALUES ('polymarket','C2',now(),'all_or_nothing'); COMMIT;",
             "au moins 2 jambes")
    db.sql("BEGIN; INSERT INTO market.combo (platform,platform_combo_id,observed_at,payoff_rule) VALUES ('polymarket','C3',now(),'all_or_nothing'); "
           "INSERT INTO market.combo_leg (combo_id,outcome_id) VALUES (currval(pg_get_serial_sequence('market.combo','id')),1),"
           "(currval(pg_get_serial_sequence('market.combo','id')),3); COMMIT;")
