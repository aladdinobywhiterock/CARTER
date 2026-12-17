"""Cas de production : schéma + rôles appliqués par un propriétaire NON superutilisateur (cluster dédié)."""
import os
import shutil
import tempfile
from pathlib import Path

import pytest

from conftest import IS_WINDOWS, ROOT as _ROOT, ROLES, SCHEMA, Cluster, _exe


def test_schema_roles_and_definer_triggers_work_without_superuser():
    missing = [name for name in ("initdb", "pg_ctl", "psql") if not Path(_exe(name)).exists()]
    if missing:
        if os.environ.get("POLYRISK_REQUIRE_POSTGRES", "0") == "1":
            pytest.fail("PostgreSQL est obligatoire mais binaires manquants : " + ", ".join(missing))
        pytest.skip("PostgreSQL 16 non disponible : " + ", ".join(missing))
    if not IS_WINDOWS and os.geteuid() == 0 and shutil.which("su") is None:
        pytest.fail("PostgreSQL lancé en root : su est requis pour exécuter sous nobody")
    work = tempfile.mkdtemp(prefix="pgtest.")
    os.chmod(work, 0o700)
    if not IS_WINDOWS and os.geteuid() == 0:
        shutil.chown(work, "nobody")
    cl = Cluster(work)
    data = str(Path(work) / "data")
    try:
        cl._run([_exe("initdb"), "-D", data, "-U", "tester"])
        if IS_WINDOWS:
            cl._run([_exe("pg_ctl"), "-D", data, "-l", str(Path(work) / "log"),
                     "-o", f"-p {cl.port} -c listen_addresses=localhost -c lc_messages=C", "start"])
        else:
            cl._run([_exe("pg_ctl"), "-D", data, "-o",
                     f"'-k {work} -c listen_addresses= -c lc_messages=C'",
                     "-l", str(Path(work) / "log"), "start"])
        cl.psql("postgres", "CREATE ROLE polyrisk_owner NOLOGIN NOSUPERUSER CREATEROLE; CREATE DATABASE np OWNER polyrisk_owner;")
        seed = (Path(__file__).parent / "seed.sql").read_text(encoding="utf-8")
        cl.psql("np", "GRANT CREATE ON DATABASE np TO polyrisk_owner; SET ROLE polyrisk_owner;\n" + SCHEMA.read_text(encoding="utf-8"))
        cl.psql("np", "SET ROLE polyrisk_owner;\n" + ROLES.read_text(encoding="utf-8"))
        migrations = _ROOT / "schema" / "migrations"
        for name in ("0064_api_tenant_identity_registry.sql", "0065_api_report_store.sql",
                     "0066_api_db_identity.sql", "0067_worm_object_lock.sql"):
            cl.psql("np", "SET ROLE polyrisk_owner;\n" + (migrations / name).read_text(encoding="utf-8"))
        cl.psql("np", "SET ROLE polyrisk_owner;\n" + seed)
        # ingest ferme une version : la garde SECURITY DEFINER lit private.report_input avec les droits du propriétaire
        cl.psql("np", "SET ROLE polyrisk_ingest; UPDATE market.market_terms_version SET valid_to='2026-07-01' WHERE market_id=1;")
        out = cl.psql("np", "SELECT count(*) FROM market.market_terms_close_event;").stdout.strip()
        assert out == "1"
        assert cl.psql("np", "SET ROLE polyrisk_engine; SELECT count(*) FROM private.risk_report;").stdout.strip() == "0"
        refused = cl.psql("np", "SET ROLE polyrisk_ingest; SELECT * FROM private.subject;", check=False)
        assert refused.returncode != 0 and "permission denied" in refused.stderr
        # Les futurs objets créés par le propriétaire ne doivent pas accorder PUBLIC par défaut.
        cl.psql("np", "SET ROLE polyrisk_owner; "
                "CREATE TABLE private.default_privilege_owner_probe (id integer); "
                "CREATE FUNCTION private.default_privilege_owner_probe_fn() RETURNS integer "
                "LANGUAGE sql IMMUTABLE AS $$ SELECT 1 $$;")
        table_public = cl.psql("np", "SELECT EXISTS (SELECT 1 FROM pg_class c CROSS JOIN LATERAL "
                               "aclexplode(coalesce(c.relacl, acldefault('r', c.relowner))) a "
                               "WHERE c.oid='private.default_privilege_owner_probe'::regclass AND a.grantee=0);").stdout.strip()
        function_public = cl.psql("np", "SELECT EXISTS (SELECT 1 FROM pg_proc p CROSS JOIN LATERAL "
                                  "aclexplode(coalesce(p.proacl, acldefault('f', p.proowner))) a "
                                  "WHERE p.oid='private.default_privilege_owner_probe_fn()'::regprocedure "
                                  "AND a.grantee=0 AND a.privilege_type='EXECUTE');").stdout.strip()
        assert table_public == "f" and function_public == "f"
        cl.psql("np", "SET ROLE polyrisk_owner; CREATE TABLE market.default_market_reader_probe (id bigint GENERATED ALWAYS AS IDENTITY);")
        market_reader_can_select = cl.psql("np", "SELECT has_table_privilege('polyrisk_market_reader', "
                                           "'market.default_market_reader_probe', 'SELECT');").stdout.strip()
        assert market_reader_can_select == "t"
        stranger_table = cl.psql("np", "SET ROLE polyrisk_market_reader; SELECT * FROM private.default_privilege_owner_probe;", check=False)
        stranger_function = cl.psql("np", "SET ROLE polyrisk_market_reader; SELECT private.default_privilege_owner_probe_fn();", check=False)
        assert stranger_table.returncode != 0 and "permission denied" in stranger_table.stderr
        assert stranger_function.returncode != 0 and "permission denied" in stranger_function.stderr

        superusers = cl.psql("np", "SELECT count(*) FROM pg_proc p JOIN pg_roles r ON r.oid = p.proowner "
                                   "WHERE p.prosecdef AND r.rolsuper;").stdout.strip()
        assert superusers == "0"  # aucune fonction SECURITY DEFINER n'appartient à un superutilisateur
    finally:
        cl._run([_exe("pg_ctl"), "-D", data, "-m", "immediate", "stop"], check=False)
        shutil.rmtree(work, ignore_errors=True)
