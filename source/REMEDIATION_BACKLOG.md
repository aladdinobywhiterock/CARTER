# POLYRISK v0.6 — backlog de remédiation après validation

État au 12/12/2026 : les lignes marquées **Vérifié** sont adossées à un test exécuté
sous PostgreSQL 16.4 (Windows et Ubuntu 24.04). Les autres restent ouvertes.

| ID | Priorité | Sujet | Correctif / livrable | Critère de fermeture | État |
|---|---|---|---|---|---|
| SEC-01 | P0 Critical | Accès lecture aux prévisions scellées | Supprimer SELECT global API/scorer ; exposer fonctions contrôlées et lecture scorer post-révélation | Tests SQL négatifs avant/après reveal passés sous PG16 | **Vérifié** — `test_forecast_api_cannot_read_or_reveal_its_own_submissions`, `test_scorer_can_read_forecasts_only_after_batch_reveal` |
| QNT-01 | P0 Critical | Matrices d'états incomplètes acceptées | Introduire `AdmissibleStateSpace` ou génération interne avec hash de contraintes | Le contre-exemple `[0,0] / [1,1]` est rejeté ou états canoniques prouvés | **Vérifié** — `test_es_bounds_rejects_incomplete_raw_state_matrix`, `test_es_bounds_rejects_tampered_state_space_fingerprint` |
| DB-01 | P1 High | `responded` et `nonresponse_code` contradictoires | CHECK exclusif et trigger qui nettoie le code à la réception | Test d'une assignation d'abord non-répondue puis répondue | **Vérifié** — `test_concurrent_nonresponse_and_forecast_serialise_without_violating_the_invariant` + contrôle négatif |
| SEC-02 | P1 High | RLS GUC contrôlable par application | Définir menace; DB identity/proxy/fonctions d'accès robustes | Test cross-tenant avec rôle compromis simulé | **Partiel** — isolation par sujet prouvée (`test_rls_isolates_parallel_sessions_by_subject`) ; identité DB/proxy non déployée |
| SEC-03 | P1 High | Permissions par défaut absentes | `ALTER DEFAULT PRIVILEGES` sur owner/schémas | Nouveau objet sans accès PUBLIC vérifié | **Vérifié** — `test_future_tables_and_functions_are_not_public_by_default`, `test_future_market_and_private_objects_revoke_public_defaults` |
| DB-02 | P1 High | Course concurrente `exactly_one` | Test multi-transaction, advisory lock ou isolation sérialisable si nécessaire | Aucun état incohérent après essais concurrents | **Vérifié** — `test_two_simultaneous_submissions_for_one_assignment_produce_exactly_one_forecast`, `test_concurrent_anchors_cannot_be_duplicated`, `test_submission_and_closure_race_never_seals_a_forecast_after_closing` |
| DB-03 | P1 High | Bootstrap rôles CREATEROLE ambigu | Script DBA bootstrap + script grants owner clairement séparés | Installation propre avec rôle owner minimal documenté | **Vérifié** — `test_non_superuser_owner` applique le DDL avec `polyrisk_owner` NOSUPERUSER |
| QNT-03 | P1 High | Sampler copule générique ignore contraintes logiques | Orchestrateur M4 choisit modèle catégoriel/états admissibles ou refuse | Test exactly_one : 0 état interdit sur tous les tirages | **Vérifié** — `test_scenario_orchestrator_fails_closed_for_hard_constraints`, `test_categorical_scenario_sampler_never_violates_exactly_one` (20 000 tirages) |
| QNT-02 | P1 High | Wrapper `horizon_pnl` perd status/shift | Déprécier dans service de publication, utiliser `HorizonResult` | API ne publie jamais un P&L sans statut | Ouvert — API absente de l'archive |
| DATA-01 | P1 High | Payload URI objet non vérifié par DB | Bucket/prefix allowlisté, hash au dépôt/rejeu, Object Lock, KMS | Test de hash corrompu et URI interdite | Ouvert — dépend de DB-05/DB-06 |
| TEST-01 | P1 High | Tests PostgreSQL sautés si absent | Job CI PostgreSQL 16 strict | Tests passent, 0 skip | **Vérifié** — 101 tests PG16, 0 skip, Windows et Linux |
| TEST-02 | P1 High | Hypothesis absent en validation | Installer `.[test]` dans CI | 2 property tests exécutés réellement | **Vérifié** — Hypothesis 6.170.9, 60 et 80 exemples |
| ARCH-01 | P1 High | API/adapters/UI/LLM non présents dans archive | Contrats OpenAPI/DTO/event avant code | Tests contractuels inter-service | Ouvert |
| ARCH-02 | P2 Medium | Module racine quantitatif volumineux | `__init__.py` devient façade ; une source par fonction | Pas de duplication et suite golden inchangée | Ouvert |
| DATA-02 | P2 Medium | Qualité/fraîcheur des snapshots à bout en bout | Pipeline qualité et freshness, statuts stale/partial/unavailable | Backfill/replay idempotents testés | Partiel — garde de snapshot testée, pipeline de backfill absent |
| SEC-04 | P2 Medium | Vérificateur d'ancrage Merkle absent de l'archive | Service de vérification, manifeste canonique, audit provider | Racine vérifiée indépendamment | Ouvert — unicité d'ancrage prouvée, vérificateur absent |
| OPS-01 | P2 Medium | Aucune CI/CD ou politique egress | CI, SBOM, secrets scan, egress deny-by-default | Tests architecture/egress bloquants | Partiel — workflow fourni et testé en conteneur, pas exécuté à distance |
| OPS-02 | P2 Medium | Aucun runbook ou restauration | Backups, restore drill, rotation KMS, incident playbooks | Exercice de restauration réussi | **Vérifié** pour la restauration (`test_backup_restore`) ; rotation KMS et playbooks ouverts |
