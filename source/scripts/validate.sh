#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

# Les tests property-based font partie de la validation obligatoire. Ne jamais
# les transformer silencieusement en tests ignorés lorsque Hypothesis manque.
python - <<'PYDEPS'
import importlib.util
import sys
missing = [name for name in ("pytest", "hypothesis", "fastapi", "pydantic", "httpx", "psycopg", "psycopg_pool")
           if importlib.util.find_spec(name) is None]
if missing:
    print("ERREUR: dépendances de test absentes: " + ", ".join(missing), file=sys.stderr)
    print("Installez le projet avec: python -m pip install -e '.[test,api,ingestion,persistence]'", file=sys.stderr)
    sys.exit(2)
PYDEPS

# Limiter le sur-abonnement BLAS rend les validations numériques plus stables en CI.
export OPENBLAS_NUM_THREADS="${OPENBLAS_NUM_THREADS:-1}"
export OMP_NUM_THREADS="${OMP_NUM_THREADS:-1}"
export MKL_NUM_THREADS="${MKL_NUM_THREADS:-1}"
# Aucun plugin pytest externe n'est requis par ces tests ; neutraliser les plugins auto-chargés
# évite des hooks de télémétrie/coverage concurrents en CI et dans les conteneurs.
export PYTEST_DISABLE_PLUGIN_AUTOLOAD="${PYTEST_DISABLE_PLUGIN_AUTOLOAD:-1}"

# Preuve archivable : si POLYRISK_JUNIT_DIR est défini, chaque étape laisse un rapport
# JUnit. La CI téléverse ce répertoire pour qu'un succès soit vérifiable après coup,
# sans avoir à rejouer les tests.
if [[ -n "${POLYRISK_JUNIT_DIR:-}" ]]; then
  mkdir -p "$POLYRISK_JUNIT_DIR"
fi
junit() { # junit <nom> -> tableau JUNIT_ARGS, sans éclatement de mots
  JUNIT_ARGS=()
  if [[ -n "${POLYRISK_JUNIT_DIR:-}" ]]; then
    JUNIT_ARGS=("--junitxml=$POLYRISK_JUNIT_DIR/$1.xml")
  fi
}

printf '\n== 1/10 Compilation Python ==\n'
python -m compileall -q polyrisk api ingestion adapters tests

printf '\n== 2/10 Architecture, smoke et contrats ==\n'
junit 02-architecture-smoke-contrats
python -m pytest -o addopts= -q "${JUNIT_ARGS[@]}" \
  tests/architecture tests/smoke tests/golden/test_contracts.py

printf '\n== 3/10 Golden et modules v0.6 ==\n'
junit 03-golden-v06
python -m pytest -o addopts= -q "${JUNIT_ARGS[@]}" \
  tests/golden/test_golden.py tests/golden/test_v06_modules.py

printf '\n== 4/10 Validations croisées — estimateur de dépendance ==\n'
junit 04-crossvalidation-fit-rho
python -m pytest -o addopts= -q "${JUNIT_ARGS[@]}" \
  tests/golden/test_crossvalidation.py -k 'fit_rho'

printf '\n== 5/10 Validations croisées — CDF, ES, scénarios, plateforme ==\n'
junit 05-crossvalidation-reste
python -m pytest -o addopts= -q "${JUNIT_ARGS[@]}" \
  tests/golden/test_crossvalidation.py -k 'not fit_rho'

printf '\n== 6/10 API v1 lecture seule ==\n'
junit 06-api-readonly
python -m pytest -o addopts= -q "${JUNIT_ARGS[@]}" tests/api

printf '\n== 7/10 Ingestion lecture seule et import utilisateur ==\n'
junit 07-ingestion-readonly
python -m pytest -o addopts= -q "${JUNIT_ARGS[@]}" tests/ingestion

printf '\n== 8/10 Intégration PostgreSQL 16 ==\n'
if [[ "${POLYRISK_REQUIRE_POSTGRES:-0}" == "1" ]]; then
  junit 08-postgresql-integration
  python -m pytest -o addopts= -q "${JUNIT_ARGS[@]}" tests/integration
else
  echo "INFO: tests PostgreSQL non exécutés dans ce mode."
  echo "      Utiliser POLYRISK_REQUIRE_POSTGRES=1 pour exiger PostgreSQL 16."
fi

# Garde indépendante du reste : elle ne lit pas les tests, elle lit les sources.
printf "\n== 9/10 Garde d'absence de capacité d'écriture ==\n"
junit 09-no-execution
python ../ci/no_execution_check.py --root .

printf '\n== 10/10 Frontend Next.js ==\n'
if [[ -d web/node_modules ]]; then
  if ! command -v pnpm >/dev/null 2>&1; then
    echo "ERREUR: pnpm est requis pour valider le frontend" >&2
    exit 2
  fi
  ( cd web && pnpm exec tsc --noEmit )
  ( cd web && pnpm test )
  ( cd web && pnpm exec next build )
  ( cd web && pnpm run --silent test:bundle )
  # Parcours de bout en bout : API réelle (uvicorn) + serveur Next.js réel.
  ( cd web && node scripts/e2e.mjs )
else
  echo "ERREUR: web/node_modules absent — le frontend n'est pas vérifiable" >&2
  echo "        Exécuter: cd web && pnpm install --frozen-lockfile" >&2
  exit 2
fi

printf '\nPOLYRISK validation runner: terminé.\n'