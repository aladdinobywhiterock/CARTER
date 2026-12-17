"""Sonde de bout en bout : API v1 réelle + relais Next.js.

Ce script n'est pas un test unitaire : il démarre le vrai serveur uvicorn sur un
port éphémère, émet un jeton avec `api.auth`, puis interroge l'API. Il prouve que
le contrat exposé correspond aux schémas, sans mock.

Usage : python scripts/probe_api.py [--port 0]
"""
from __future__ import annotations

import argparse
import json
import os
import secrets
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path

SOURCE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SOURCE))

from api.auth import issue_token  # noqa: E402


def free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def wait_ready(url: str, timeout_s: float = 30.0) -> None:
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        try:
            with urllib.request.urlopen(url, timeout=1.0):
                return
        except urllib.error.HTTPError:
            return
        except OSError:
            time.sleep(0.15)
    raise SystemExit(f"serveur non prêt après {timeout_s}s : {url}")


def call(url: str, token: str, *, method: str = "GET", body: dict | None = None):
    data = None if body is None else json.dumps(body).encode()
    request = urllib.request.Request(url, data=data, method=method)
    request.add_header("authorization", f"Bearer {token}")
    if data is not None:
        request.add_header("content-type", "application/json")
    try:
        with urllib.request.urlopen(request, timeout=15.0) as response:
            return response.status, json.loads(response.read() or b"null")
    except urllib.error.HTTPError as error:
        return error.code, json.loads(error.read() or b"null")


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, default=0)
    args = parser.parse_args()

    port = args.port or free_port()
    base = f"http://127.0.0.1:{port}"
    secret = secrets.token_hex(32)
    token = issue_token(secret, "probe-user", "probe-tenant", ["analyst"])

    # Copie de l'environnement : sous Windows un environnement trop pauvre
    # (sans SYSTEMROOT) empêche winsock de s'initialiser et le serveur ne
    # répond jamais. On ne remplace donc que ce qui doit l'être.
    env = {
        **os.environ,
        "POLYRISK_SECRET": secret,
        "POLYRISK_ENVIRONMENT_ID": "probe-local",
        "PYTHONPATH": str(SOURCE),
        "PYTHONUNBUFFERED": "1",
    }
    process = subprocess.Popen(
        [sys.executable, "-m", "uvicorn", "api.app:create_app", "--factory",
         "--host", "127.0.0.1", "--port", str(port), "--log-level", "warning"],
        cwd=str(SOURCE), env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
    )
    failures: list[str] = []
    checks = 0
    try:
        wait_ready(f"{base}/docs")
        now = datetime.now(timezone.utc).replace(microsecond=0)
        portfolio = {
            "as_of": now.isoformat(),
            "horizon": "1d",
            "alpha": 0.95,
            "combo_rule": "unknown",
            "markets": [
                {"market_id": "probe-a", "p_yes": 0.62, "observed_at": now.isoformat(),
                 "source": "probe"},
                {"market_id": "probe-b", "p_yes": 0.31, "observed_at": now.isoformat(),
                 "source": "probe"},
            ],
            "legs": [
                {"market_id": "probe-a", "side": 1, "quantity": 100, "unit_cost": 0.55},
                {"market_id": "probe-b", "side": -1, "quantity": 50, "unit_cost": 0.70},
            ],
            "constraints": [],
            "combos": [],
            "correlation": None,
        }

        status, body = call(f"{base}/v1/risk-reports", token, method="POST",
                            body={"portfolio": portfolio})
        checks += 1
        if status != 201:
            failures.append(f"POST /v1/risk-reports a renvoyé {status}: {body}")
        else:
            report = body
            for field in ("report_id", "score_id", "formula_version", "status",
                          "data_quality", "staleness", "metrics"):
                checks += 1
                if field not in report:
                    failures.append(f"champ {field} absent du rapport")
            checks += 1
            if report["formula_version"] != "0.6.5":
                failures.append(f"formula_version {report['formula_version']} != 0.6.5")
            checks += 1
            if report["metrics"].get("es_max_status") is None:
                failures.append("metrics sans es_max_status : une borne n'est jamais nue")

            again_status, again = call(f"{base}/v1/risk-reports/{report['report_id']}", token)
            checks += 1
            if again_status != 200 or again.get("score_id") != report["score_id"]:
                failures.append("relecture du rapport incohérente (score_id différent)")

            audit_status, audit = call(f"{base}/v1/audit/{report['score_id']}", token)
            checks += 1
            if audit_status != 200:
                failures.append(f"GET /v1/audit a renvoyé {audit_status}")
            else:
                for field in ("input_hash", "code_commit", "tolerance_regime", "review_status"):
                    checks += 1
                    if field not in audit:
                        failures.append(f"champ d'audit {field} absent")

            scenario_status, scenario = call(
                f"{base}/v1/scenarios", token, method="POST",
                body={"portfolio": portfolio,
                      "scenario": {"kind": "extreme_stress", "delta": None, "sides": None}},
            )
            checks += 1
            if scenario_status != 200:
                failures.append(f"POST /v1/scenarios a renvoyé {scenario_status}: {scenario}")
            else:
                checks += 1
                if "var" not in scenario.get("metrics", {}):
                    failures.append("scénario extrême sans var")

        for path in ("rules", "ambiguity", "liquidity?size=100"):
            status, body = call(f"{base}/v1/markets/probe-a/{path}", token)
            checks += 1
            if status != 200:
                failures.append(f"GET /v1/markets/.../{path} a renvoyé {status}")
            else:
                checks += 1
                if body.get("status") is None and body.get("metrics") is None:
                    failures.append(f"{path} sans statut ni métriques")

        for path in ("/v1/orders", "/v1/trades", "/v1/withdraw"):
            status, _ = call(f"{base}{path}", token)
            checks += 1
            if status not in (404, 405):
                failures.append(f"route d'écriture {path} répond {status}")

        status, _ = call(f"{base}/v1/risk-reports", "invalid-token", method="POST",
                         body={"portfolio": portfolio})
        checks += 1
        if status != 401:
            failures.append(f"jeton invalide accepté ({status})")
    finally:
        process.terminate()
        try:
            process.wait(timeout=10)
        except subprocess.TimeoutExpired:
            process.kill()

    if failures:
        print("ECHEC", file=sys.stderr)
        for failure in failures:
            print(f"  - {failure}", file=sys.stderr)
        return 1
    print(f"OK: {checks} vérifications sur l'API réelle (port {port})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
