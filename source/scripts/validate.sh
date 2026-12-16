#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

# Les tests property-based font partie de la validation obligatoire. Ne jamais
# les transformer silencieusement en tests ignorés lorsque Hypothesis manque.
python - <<'PYDEPS'
import importlib.util
import sys
missing = [name for name in ("pytest", "hypothesis", "fastapi", "pydantic")
           if importlib.util.find_spec(name) is None]
if missing:
    print("ERREUR: dépendances de test absentes: " + ", ".join(missing), file=sys.stderr)
    print("Installez le projet avec: python -m pip install -e '.[test,api]'", file=sys.stderr)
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

printf '\n== 1/7 Compilation Python ==\n'
python -m compileall -q polyrisk api tests

printf '\n== 2/7 Architecture, smoke et contrats ==\n'
junit 02-architecture-smoke-contrats
python -m pytest -o addopts= -q "${JUNIT_ARGS[@]}" \
  tests/architecture tests/smoke tests/golden/test_contracts.py

printf '\n== 3/7 Golden et modules v0.6 ==\n'
junit 03-golden-v06
python -m pytest -o addopts= -q "${JUNIT_ARGS[@]}" \
  tests/golden/test_golden.py tests/golden/test_v06_modules.py

printf '\n== 4/7 Validations croisées — estimateur de dépendance ==\n'
junit 04-crossvalidation-fit-rho
python -m pytest -o addopts= -q "${JUNIT_ARGS[@]}" \
  tests/golden/test_crossvalidation.py -k 'fit_rho'

printf '\n== 5/7 Validations croisées — CDF, ES, scénarios, plateforme ==\n'
junit 05-crossvalidation-reste
python -m pytest -o addopts= -q "${JUNIT_ARGS[@]}" \
  tests/golden/test_crossvalidation.py -k 'not fit_rho'

printf '\n== 6/7 API v1 lecture seule ==\n'
junit 06-api-readonly
python -m pytest -o addopts= -q "${JUNIT_ARGS[@]}" tests/api

printf '\n== 7/7 Intégration PostgreSQL 16 ==\n'
if [[ "${POLYRISK_REQUIRE_POSTGRES:-0}" == "1" ]]; then
  junit 07-postgresql-integration
  python -m pytest -o addopts= -q "${JUNIT_ARGS[@]}" tests/integration
else
  echo "INFO: tests PostgreSQL non exécutés dans ce mode."
  echo "      Utiliser POLYRISK_REQUIRE_POSTGRES=1 pour exiger PostgreSQL 16."
fi

printf '\nPOLYRISK validation runner: terminé.\n'
