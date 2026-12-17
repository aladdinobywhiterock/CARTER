# POLYRISK Core v0.6.5 — noyau quantitatif et durcissement DB

Ce paquet contient le noyau quantitatif Python, le schéma PostgreSQL cible, le modèle de rôles/RLS, les migrations Crowd 0062/0063, les tests et la CI de validation.

**Ce paquet ne constitue pas l'application complète POLYRISK.** Les connecteurs plateformes, ingestion live, API FastAPI, interface, service IA, KMS/secret manager, réseau de production, observabilité et exploitation restent à développer ou à intégrer.

## État de la livraison

- Noyau quantitatif pur : fonctions de risque, blocs logiques, ES/VaR, réconciliation des marges, copules et backtests.
- Espaces d'états : ES et réconciliation refusent les ensembles incomplets ; les états logiques contraints proviennent du constructeur contrôlé `admissible_state_space`.
- Scénarios : `simulate_portfolio_outcomes` refuse une copule générique quand une contrainte logique dure existe et exige une distribution explicite sur l'espace admissible avec marges vérifiées.
- Crowd : rôles distincts d'API, d'opérateur de lot et de scorer ; RLS ; API sans lecture directe des prévisions ; migration 0063 qui supprime aussi les anciens privilèges colonne.
- Assignations : une réponse et une non-réponse sont mutuellement exclusives ; insertion toujours non-répondue tant que la prévision n'est pas effectivement scellée.
- Reproductibilité : seed, algorithme RNG et fingerprints sont conservés par le noyau.
- CI : matrices Python 3.12/3.13 et PostgreSQL 16 strictes, à exécuter dans le dépôt distant.

## Installation

Prérequis : Python 3.12 ou 3.13, NumPy 2.x et SciPy 1.14+.

```bash
python -m venv .venv
source .venv/bin/activate
python -m pip install --upgrade pip
python -m pip install -e '.[test]'
python -m compileall -q polyrisk tests
./scripts/validate.sh
```

Les tests property-based font partie de la validation. Ne pas utiliser de shim pour Hypothesis et ne pas compter un skip comme un succès. Le runner échoue explicitement si `pytest` ou `hypothesis` n'est pas installé.

## Validation PostgreSQL

Prérequis pour les tests SQL : PostgreSQL 16 (`initdb`, `pg_ctl`, `psql`) et extensions `pgcrypto`, `btree_gist`.

```bash
POLYRISK_REQUIRE_POSTGRES=1 ./scripts/validate.sh
```

Le mode strict échoue si PostgreSQL manque. La suite crée un cluster temporaire sur socket Unix sans écoute TCP et applique le schéma sous un propriétaire `NOLOGIN`, `NOSUPERUSER`, distinct des rôles applicatifs.

## Installation SQL

### Base neuve

1. créer le rôle propriétaire de schéma applicatif, `NOLOGIN`, `NOSUPERUSER` ;
2. appliquer `schema/schema_v0.6.sql` sous ce propriétaire ;
3. appliquer `schema/roles_v0.6.sql` sous ce propriétaire avec le droit de créer les rôles `NOLOGIN` prescrits ;
4. appliquer `schema/migrations/0063_crowd_column_privilege_minimisation.sql` comme réconciliation ACL finale ;
5. exécuter les tests PostgreSQL en mode strict avant de connecter un service.

### Base existante ayant déjà appliqué 0062

Après sauvegarde vérifiée et répétition sur un clone, appliquer `schema/migrations/0063_crowd_column_privilege_minimisation.sql` sous le propriétaire des objets. Ne pas réécrire un fichier de migration 0062 déjà appliqué et checksumé : conserver l'artefact historique exact et appliquer 0063 comme migration additive. Voir `MIGRATION_GUIDE_v0.6.5.md`.

## Modèle de sécurité Crowd

- `polyrisk_forecast_api` lit les métadonnées et ses propres assignations filtrées RLS ; il soumet via `private.submit_forecast()` et ne lit pas le contenu de prévision.
- `polyrisk_batch_operator` gère les lots et assignations mais ne lit pas les prévisions et ne peut pas forger `responded`/`responded_at`.
- `polyrisk_scorer` lit après révélation uniquement les colonnes nécessaires au scoring ; il n'a pas accès aux textes chiffrés, au `payload_key_id`, aux handles ou aux métadonnées sujet.
- `forecaster_is_current_subject()` refuse un sujet effacé, expiré ou dont la clé est détruite.

**Limite importante :** pour les prévisions Crowd, l'identité sujet est encore transmise par le GUC `polyrisk.subject_id`. Cela protège contre les bugs de filtrage, pas contre une compromission totale du service partagé capable de définir le GUC. Pour la persistance des rapports API, SEC-02 (migration 0066) lie le contexte RLS à `session_user` via `private.api_db_principal` : un GUC forgé est ignoré, un rôle de connexion = un couple (tenant, sujet). La preuve RDS IAM réelle reste à faire au déploiement AWS.

## État de validation de cette livraison

Le rapport `REMEDIATION_REPORT_v0.6.5.md` et `VALIDATION_EVIDENCE_v0.6.5.txt` donnent les commandes et résultats exacts.

Dans l'environnement d'exécution final : **278 tests passent, 0 échec, 0 ignoré**, dont 101 tests d'intégration PostgreSQL 16 et les 2 propriétés Hypothesis réellement exécutées (pytest 9.1.1, Hypothesis 6.170.9). `scripts/validate.sh` passe ses 6 étapes. Le SQL est **validé en runtime** : schéma, rôles, migration 0063, RLS, privilèges, concurrence multi-session, sauvegarde/restauration et purge d'un sujet.

Reste non prouvé : l'intégration KMS/HSM (DB-06), le stockage objet WORM (DB-05), la migration rejouée sur un dump client réel avec grants historiques, et le pooling de connexions.

Le harnais est en revanche portable : le même `scripts/validate.sh` donne 278 passed / 0 skipped sous Windows et sur Ubuntu 24.04, et produit des rapports JUnit que la CI téléverse. Le workflow GitHub Actions est fourni mais sa réussite distante doit encore être observée. Le paquet n'est pas certifié production.

## Documents

- `POLYRISK_SPEC_v0.6.md` : spécification technique de référence.
- `REVISION_NOTES_v0.6.5.md` : notes de version.
- `REMEDIATION_REPORT_v0.6.5.md` : changements et preuves.
- `SECURITY_ACCESS_MATRIX.md` : matrice d'accès et limites.
- `MIGRATION_GUIDE_v0.6.5.md` : procédure de migration.
- `TARGET_SERVICE_CONTRACTS.md` : contrats à figer avant les services applicatifs.
- `ARCHITECTURE_VALIDATION_REPORT.md` et `REMEDIATION_BACKLOG.md` : historique de l'audit initial et backlog.
