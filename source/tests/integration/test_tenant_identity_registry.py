"""Contrat PostgreSQL du registre tenant / sujet externe."""


def _identity_rows(db):
    return db.sql("""
        INSERT INTO private.tenant (issuer, external_tenant)
        VALUES ('https://issuer.example', 'org:alpha')
        RETURNING id;
    """)


def test_tenant_subject_registry_resolves_opaque_external_ids(db):
    tenant_id = _identity_rows(db)
    subject_id = db.sql("""
        INSERT INTO private.subject (hmac_key_id, cipher_key_id, retention_until)
        VALUES ('hmac-test', 'cipher-test', now() + interval '1 year')
        RETURNING id;
    """)
    link_id = db.sql(f"""
        INSERT INTO private.tenant_subject (tenant_id, subject_id, issuer_subject)
        VALUES ('{tenant_id}', '{subject_id}', 'user:opaque-42')
        RETURNING id;
    """)
    assert db.one(f"""
        SELECT t.external_tenant || '|' || ts.issuer_subject || '|' || (ts.subject_id = '{subject_id}')::text
          FROM private.tenant t
          JOIN private.tenant_subject ts ON ts.tenant_id = t.id
         WHERE ts.id = '{link_id}' AND ts.revoked_at IS NULL;
    """) == "org:alpha|user:opaque-42|true"


def test_tenant_subject_external_identity_is_unique_within_tenant(db):
    tenant_id = _identity_rows(db)
    subject_ids = db.sql("""
        INSERT INTO private.subject (hmac_key_id, cipher_key_id, retention_until)
        VALUES ('hmac-a', 'cipher-a', now() + interval '1 year'),
               ('hmac-b', 'cipher-b', now() + interval '1 year')
        RETURNING id;
    """).splitlines()
    assert len(subject_ids) == 2
    db.sql(f"""
        INSERT INTO private.tenant_subject (tenant_id, subject_id, issuer_subject)
        VALUES ('{tenant_id}', '{subject_ids[0]}', 'same-external-user');
    """)
    db.fails(f"""
        INSERT INTO private.tenant_subject (tenant_id, subject_id, issuer_subject)
        VALUES ('{tenant_id}', '{subject_ids[1]}', 'same-external-user');
    """, "duplicate key")


def test_tenant_registry_is_not_readable_by_report_service_roles(db):
    assert db.one("""
        SELECT has_table_privilege('polyrisk_forecast_api', 'private.tenant', 'SELECT')::text
            || '|' ||
               has_table_privilege('polyrisk_forecast_api', 'private.tenant_subject', 'SELECT')::text;
    """) == "false|false"


def test_revoked_tenant_subject_link_is_retained(db):
    tenant_id = _identity_rows(db)
    subject_id = db.sql("""
        INSERT INTO private.subject (hmac_key_id, cipher_key_id, retention_until)
        VALUES ('hmac-revoke', 'cipher-revoke', now() + interval '1 year')
        RETURNING id;
    """)
    link_id = db.sql(f"""
        INSERT INTO private.tenant_subject (tenant_id, subject_id, issuer_subject)
        VALUES ('{tenant_id}', '{subject_id}', 'revocable-user')
        RETURNING id;
    """)
    db.sql(f"""
        UPDATE private.tenant_subject SET revoked_at = now() WHERE id = '{link_id}';
    """)
    assert db.one(f"""
        SELECT (revoked_at IS NOT NULL)::text
          FROM private.tenant_subject WHERE id = '{link_id}';
    """) == "true"
