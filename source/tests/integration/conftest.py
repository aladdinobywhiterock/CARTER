"""Harnais PostgreSQL 16 : un cluster jetable, une base modèle avec le schéma, puis une base
clonée par test. Aucun accès réseau (socket Unix sur POSIX, TCP loopback sur Windows).

Variables : POLYRISK_SCHEMA (défaut schema/schema_v0.6.sql), POLYRISK_ROLES (optionnel),
POLYRISK_PGBIN (défaut /usr/lib/postgresql/16/bin sur POSIX, déduit du PATH sur Windows).
Les tests sont ignorés si PostgreSQL manque, sauf POLYRISK_REQUIRE_POSTGRES=1 où l'absence
de PostgreSQL fait échouer la CI.
"""
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import uuid
from pathlib import Path

import pytest

IS_WINDOWS = os.name == "nt"
ROOT = Path(__file__).resolve().parents[2]


def _default_pgbin() -> str:
    if IS_WINDOWS:
        found = shutil.which("pg_ctl")
        return str(Path(found).parent) if found else r"C:\Program Files\PostgreSQL\16\bin"
    return "/usr/lib/postgresql/16/bin"


def _exe(name: str) -> str:
    suffix = ".exe" if IS_WINDOWS else ""
    return str(Path(PGBIN) / (name + suffix))


PGBIN = os.environ.get("POLYRISK_PGBIN", _default_pgbin())
SCHEMA = Path(os.environ.get("POLYRISK_SCHEMA", ROOT / "schema" / "schema_v0.6.sql"))
ROLES = Path(os.environ["POLYRISK_ROLES"]) if os.environ.get("POLYRISK_ROLES") else ROOT / "schema" / "roles_v0.6.sql"


class SqlError(Exception):
    pass


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class Cluster:
    def __init__(self, workdir: str):
        self.dir = workdir
        # Sur Windows il n'y a pas de socket Unix : le cluster écoute en TCP sur loopback.
        self.port = _free_port() if IS_WINDOWS else None
        self._sqlfile = Path(workdir) / "stmt.sql"

    def _run(self, args, stdin: str | None = None, check=True):
        # POSIX : exécuter sous l'utilisateur courant (ou nobody en CI root). Windows :
        # exécution directe. Sur Windows, `capture_output` (pipes) bloque le process
        # appelant aussi longtemps que le serveur PostgreSQL reste en vie : on passe
        # par des fichiers redirigés et on reconstruit le résultat.
        if IS_WINDOWS:
            out_path = Path(self.dir) / "run.out"
            err_path = Path(self.dir) / "run.err"
            with open(os.devnull, "rb") as devnull, \
                    open(out_path, "wb") as out_fh, open(err_path, "wb") as err_fh:
                proc = subprocess.run(args, stdin=devnull, stdout=out_fh,
                                      stderr=err_fh, timeout=180)
            p = subprocess.CompletedProcess(
                args, proc.returncode,
                out_path.read_text(encoding="utf-8", errors="replace"),
                err_path.read_text(encoding="utf-8", errors="replace"),
            )
        else:
            if os.geteuid() == 0:
                if shutil.which("su") is None:
                    raise SqlError("su est requis lorsque le harnais PostgreSQL est lancé en root")
                runner = ["su", "-s", "/bin/bash", "nobody", "-c", " ".join(args)]
            else:
                runner = ["bash", "-lc", " ".join(args)]
            p = subprocess.run(runner, input=stdin, capture_output=True, text=True, timeout=180)
        if check and p.returncode != 0:
            raise SqlError((p.stderr or p.stdout).strip())
        return p

    def _conn(self, db: str, user: str = "tester") -> list[str]:
        """Options de connexion partagées par psql, pg_dump et pg_restore."""
        if IS_WINDOWS:
            return ["-h", "127.0.0.1", "-p", str(self.port), "-U", user, "-d", db]
        return ["-h", self.dir, "-U", user, "-d", db]

    def psql(self, db: str, sql: str, user: str = "tester", check=True):
        if IS_WINDOWS:
            self._sqlfile.write_text(sql, encoding="utf-8")
            args = [_exe("psql"), *self._conn(db, user),
                    "-X", "-q", "-At", "-v", "ON_ERROR_STOP=1", "-f", str(self._sqlfile)]
            return self._run(args, check=check)
        cmd = [f"{PGBIN}/psql", *self._conn(db, user), "-X", "-q", "-At",
               "-v", "ON_ERROR_STOP=1", "-f", "-"]
        return self._run(cmd, stdin=sql, check=check)

    def spawn(self, db: str, sql: str, user: str = "tester") -> "Spawned":
        """Démarre une session psql sans attendre, pour les tests de concurrence.

        Chaque session écrit sa requête et ses sorties dans des fichiers qui lui sont
        propres : deux sessions simultanées ne peuvent pas se marcher dessus, et aucun
        pipe ne reste ouvert tant que le serveur vit (ce qui bloquerait l'appelant sous
        Windows).
        """
        stem = Path(self.dir) / f"spawn-{uuid.uuid4().hex}"
        sqlfile = stem.with_name(stem.name + ".sql")
        out = stem.with_name(stem.name + ".out")
        err = stem.with_name(stem.name + ".err")
        sqlfile.write_text(sql, encoding="utf-8")
        if IS_WINDOWS:
            args = [_exe("psql"), *self._conn(db, user),
                    "-X", "-q", "-At", "-v", "ON_ERROR_STOP=1", "-f", str(sqlfile)]
        else:
            psql = [f"{PGBIN}/psql", *self._conn(db, user), "-X", "-q", "-At",
                    "-v", "ON_ERROR_STOP=1", "-f", str(sqlfile)]
            if os.geteuid() == 0:
                if shutil.which("su") is None:
                    raise SqlError("su est requis lorsque le harnais PostgreSQL est lancé en root")
                args = ["su", "-s", "/bin/bash", "nobody", "-c", " ".join(psql)]
            else:
                args = ["bash", "-lc", " ".join(psql)]
        handles = (open(out, "wb"), open(err, "wb"))
        proc = subprocess.Popen(args, stdin=subprocess.DEVNULL, stdout=handles[0], stderr=handles[1])
        return Spawned(proc, handles, (out, err))

    def dump(self, db: str, path: Path) -> str:
        """`pg_dump` en format personnalisé : fidèle pour un aller-retour complet."""
        if IS_WINDOWS:
            args = [_exe("pg_dump"), *self._conn(db), "-Fc", "-f", str(path)]
            self._run(args)
        else:
            cmd = [f"{PGBIN}/pg_dump", *self._conn(db), "-Fc", "-f", str(path)]
            self._run(cmd)
        return str(path)

    def restore(self, db: str, path: Path) -> str:
        """`pg_restore` dans une base vide : les erreurs sont remontées, donc un schéma ou un
        objet perdu fait échouer le test au lieu de passer silencieusement."""
        if IS_WINDOWS:
            args = [_exe("pg_restore"), *self._conn(db), "--no-owner", "--exit-on-error",
                    str(path)]
            self._run(args)
        else:
            cmd = [f"{PGBIN}/pg_restore", *self._conn(db), "--no-owner", "--exit-on-error",
                   str(path)]
            self._run(cmd)
        return db


class Spawned:
    """Session psql asynchrone. `wait()` renvoie un `CompletedProcess` comparable à `psql`."""

    def __init__(self, proc, handles, paths):
        self.proc, self._handles, self._paths = proc, handles, paths

    def wait(self, timeout: float = 120) -> subprocess.CompletedProcess:
        code = self.proc.wait(timeout=timeout)
        for handle in self._handles:
            handle.close()
        out, err = (path.read_text(encoding="utf-8", errors="replace") for path in self._paths)
        return subprocess.CompletedProcess(self.proc.args, code, out, err)


class DB:
    def __init__(self, cluster: Cluster, name: str):
        self.cluster, self.name = cluster, name

    def sql(self, script: str, user: str = "tester") -> str:
        return self.cluster.psql(self.name, script, user).stdout.strip()

    def fails(self, script: str, match: str, user: str = "tester") -> str:
        p = self.cluster.psql(self.name, script, user, check=False)
        assert p.returncode != 0, f"la requête aurait dû échouer ({match!r}) :\n{script}\n{p.stdout}"
        assert match.lower() in p.stderr.lower(), f"message attendu {match!r}, reçu :\n{p.stderr}"
        return p.stderr

    def one(self, query: str, user: str = "tester") -> str:
        return self.sql(query, user)


def _postgres_unavailable(reason: str) -> None:
    if os.environ.get("POLYRISK_REQUIRE_POSTGRES", "0") == "1":
        pytest.fail(f"PostgreSQL est obligatoire dans ce job mais indisponible : {reason}")
    pytest.skip(f"PostgreSQL 16 non disponible : {reason}")


@pytest.fixture(scope="session")
def cluster():
    missing = [name for name in ("initdb", "pg_ctl", "psql") if not Path(_exe(name)).exists()]
    if missing:
        _postgres_unavailable("binaires manquants : " + ", ".join(missing))
    if not IS_WINDOWS and os.geteuid() == 0 and shutil.which("su") is None:
        _postgres_unavailable("su absent en exécution root ; utiliser un utilisateur non-root")

    work = tempfile.mkdtemp(prefix="pgtest.")
    os.chmod(work, 0o700)
    if not IS_WINDOWS and os.geteuid() == 0:
        shutil.chown(work, "nobody")
    c = Cluster(work)
    data = str(Path(work) / "data")
    try:
        c._run([_exe("initdb"), "-D", data, "-U", "tester"])
        if IS_WINDOWS:
            # `lc_messages=C` : les tests asserent les messages PostgreSQL anglais
            # ("permission denied") ; une locale française les traduirait.
            c._run([_exe("pg_ctl"), "-D", data, "-l", str(Path(work) / "log"),
                    "-o", f"-p {c.port} -c listen_addresses=localhost -c lc_messages=C", "start"])
        else:
            c._run([_exe("pg_ctl"), "-D", data, "-o",
                    f"'-k {work} -c listen_addresses= -c lc_messages=C'",
                    "-l", str(Path(work) / "log"), "start"])
        # Le propriétaire applicatif du schéma de test n'est jamais superutilisateur.
        # `tester` reste administrateur du cluster uniquement pour créer la base et les rôles.
        c.psql("postgres", "CREATE ROLE polyrisk_owner NOLOGIN NOSUPERUSER CREATEROLE; "
                            "CREATE DATABASE tpl OWNER polyrisk_owner;")
        c.psql("tpl", "SET ROLE polyrisk_owner;\n" + SCHEMA.read_text(encoding="utf-8"))
        if ROLES.exists():
            c.psql("tpl", "SET ROLE polyrisk_owner;\n" + ROLES.read_text(encoding="utf-8"))
        migration = ROOT / "schema" / "migrations" / "0064_api_tenant_identity_registry.sql"
        c.psql("tpl", "SET ROLE polyrisk_owner;\n" + migration.read_text(encoding="utf-8"))
        storage = ROOT / "schema" / "migrations" / "0065_api_report_store.sql"
        c.psql("tpl", "SET ROLE polyrisk_owner;\n" + storage.read_text(encoding="utf-8"))
        identity = ROOT / "schema" / "migrations" / "0066_api_db_identity.sql"
        c.psql("tpl", "SET ROLE polyrisk_owner;\n" + identity.read_text(encoding="utf-8"))
        worm = ROOT / "schema" / "migrations" / "0067_worm_object_lock.sql"
        c.psql("tpl", "SET ROLE polyrisk_owner;\n" + worm.read_text(encoding="utf-8"))
        c.psql("tpl", "SET ROLE polyrisk_owner;\n" + (Path(__file__).parent / "seed.sql").read_text(encoding="utf-8"))
        yield c
    finally:
        c._run([_exe("pg_ctl"), "-D", data, "-m", "immediate", "stop"], check=False)
        shutil.rmtree(work, ignore_errors=True)


@pytest.fixture()
def db(cluster):
    name = "t_" + uuid.uuid4().hex[:10]
    cluster.psql("postgres", f"CREATE DATABASE {name} TEMPLATE tpl;")
    try:
        yield DB(cluster, name)
    finally:
        cluster.psql("postgres", f"DROP DATABASE IF EXISTS {name} WITH (FORCE);", check=False)
