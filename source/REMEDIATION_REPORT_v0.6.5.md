# POLYRISK v0.6.5 — rapport de remédiation et validation

**Statut :** correctif livré pour les privilèges SQL Crowd, les tests d'architecture et le packaging. **Pas encore validé en runtime PostgreSQL 16 et pas prêt pour la production.**

## 1. Résumé exécutif

Cette version applique directement les remédiations sur la branche v0.6 : elle ne se limite pas à formuler des recommandations.

Le correctif principal est la migration additive `schema/migrations/0063_crowd_column_privilege_minimisation.sql`. Elle traite le cas où une base a conservé d'anciens privilèges au niveau colonne. Dans PostgreSQL, un `REVOKE ALL` au niveau table ne supprime pas les autorisations accordées individuellement sur des colonnes ; la migration révoque donc également les privilèges de colonnes avant de réattribuer la matrice minimale.

La migration réduit aussi les colonnes accessibles au rôle scorer, retire à ce dernier l'accès aux métadonnées des sujets et vérifie que le sujet utilisé par l'API est toujours actif, dans sa période de rétention et associé à une clé non détruite.

## 2. Changements effectivement appliqués

### 2.1 Sécurité Crowd / PostgreSQL

- Ajout de `0063_crowd_column_privilege_minimisation.sql`, réexécutable et transactionnelle.
- Révocation des privilèges table ET colonne hérités sur `subject`, `forecaster`, `forecast_batch`, `forecast_assignment`, `batch_anchor`, `forecast`, `forecast_score` et `forecaster_score_history`.
- Réattribution explicite des seules colonnes nécessaires au scorer : identifiants techniques, probabilité, benchmark, snapshot, horodatage, reçu et chaînage de révision. Les champs chiffrés `thesis_cipher`, `falsifiers_cipher` et `payload_key_id` ne sont pas lisibles par le scorer.
- Aucun accès de lecture direct à `subject` pour l'API, l'opérateur de lot ou le scorer ; aucun accès du scorer à `subject_id`, aux handles ou aux clés du forecaster.
- RLS réinstallée de façon idempotente sur les prévisions et assignations. Le scorer ne voit que les lots révélés/scorés.
- Les permissions d'exécution des fonctions Crowd sensibles sont réinitialisées puis réattribuées au rôle opérationnel attendu.
- `forecaster_is_current_subject()` refuse un sujet effacé, dont la rétention est échue ou dont la clé de chiffrement est détruite.
- Le trigger d'insertion d'assignation impose `responded=false` et `responded_at=NULL`, même si une insertion privilégiée tente de fournir le contraire.
- Ajout de tests d'intégration pour grants historiques table/colonne, répétabilité de la migration, accès limité du scorer, visibilité des assignations du seul sujet courant et protection contre la réponse forgée.

### 2.2 Packaging et documentation

- Version package portée à `0.6.5`.
- Migration 0063 intégrée au wheel et à la distribution source.
- Matrice des accès, guide de migration, rapport de remédiation et notes de version mis à jour.
- Runner de validation conserve un contrôle explicite des dépendances de test ; il ne transforme pas silencieusement une dépendance absente en succès.

## 3. Matrice d'accès visée

| Rôle | Droits pertinents après migration |
|---|---|
| `polyrisk_forecast_api` | Lit les métadonnées de lot et ses propres assignations via RLS ; soumission via `private.submit_forecast()` ; aucun accès direct à `forecast`, `subject`, `forecaster` ou `batch_anchor`. |
| `polyrisk_batch_operator` | Crée/ferme/ancre les lots et gère les assignations ; ne peut pas écrire `responded`/`responded_at` et ne lit pas le contenu des prévisions. |
| `polyrisk_scorer` | Lit uniquement les colonnes techniques nécessaires des prévisions révélées/scorées et les assignations révélées ; ne lit aucun champ chiffré, handle ou identifiant de sujet. Peut ajouter des scores/historiques. |
| `polyrisk_privacy` | Accès circonscrit aux procédures d'effacement et aux données personnelles nécessaires. |

Cette matrice est celle définie par les ACL, RLS et fonctions de la cible SQL. Elle est désormais **vérifiée par exécution** sur PostgreSQL 16.4 (voir §4bis).

## 4. Tests exécutés localement

Environnement de préparation initial : Python 3.13.5, NumPy 2.3.5, SciPy 1.17.0, pytest 9.0.2. Aucun binaire PostgreSQL, Docker ou Podman n'est présent.

Exécution finale de référence (11/12/2026) : Python 3.12.10, pytest 9.1.1, Hypothesis 6.170.9, PostgreSQL 16.4 portable.

| Groupe | Résultat observé |
|---|---:|
| Compilation `compileall` | PASS |
| Architecture + smoke + contrats | 63 passed |
| Golden + modules | 62 passed |
| Cross-validation `fit_rho` | 5 passed |
| Cross-validation autres validations | 47 passed |
| **Total Python (sans PostgreSQL)** | **177 passed, 0 skipped** |
| Tests PostgreSQL 16 | 101 passed, 0 skipped |
| **Total suite complète** | **278 passed, 0 failed, 0 skipped** |
| Runner `scripts/validate.sh` | 6/6 étapes PASS |

**Précision sur Hypothesis :** Hypothesis 6.170.9 est réellement installé et les deux propriétés (`test_n_equiv_bounds_and_split_invariance`, `test_liquidation_properties`) s'exécutent dans les étapes 3/6 et 4/6. Aucun shim, aucun skip.

**Précision sur SQL :** `schema_v0.6.sql`, `roles_v0.6.sql` puis la migration `0063` s'appliquent sur un cluster neuf par un propriétaire non-superutilisateur ; 0063 est rejouable. Les 101 tests d'intégration incluent les triggers, la RLS, la matrice de privilèges, la concurrence multi-session, la sauvegarde/restauration et la purge d'un sujet.

## 4bis. Tests de concurrence, de sauvegarde et de purge

Ajoutés après la première exécution PostgreSQL, ils constituent les preuves des points 4 et 6 de la §5 :

| Test | Propriété prouvée |
|---|---|
| `test_concurrency.py` (8 scénarios) | Double soumission simultanée → une seule prévision ; non-réponse concurrente sérialisée ; course soumission/clôture sans prévision postérieure à `closed_at` ; ancrage dupliqué refusé ; isolation RLS de 6 sessions parallèles. |
| `test_backup_restore.py` (3 scénarios) | `pg_dump -Fc`/`pg_restore` sur base vierge restitue schéma, gardes, privilèges et RLS ; purge d'un sujet en cascade avec dissociation du forecaster ; une sauvegarde prise après purge ne ressuscite pas le sujet. |

Le test adversarial de RLS demandé au point 4 est donc partiellement couvert : les sessions concurrentes et le changement de contexte sujet sont testés, **le pooling de connexions ne l'est pas** (aucun pooler dans l'environnement).

## 5. Contrôles encore obligatoires

1. ~~Installer `.[test]` et exécuter les propriétés Hypothesis sans shim.~~ **Fait.**
2. ~~Exécuter `POLYRISK_REQUIRE_POSTGRES=1 ./scripts/validate.sh` sur PostgreSQL 16.~~ **Fait** (6/6, 278 passed). La validation a été faite sous Windows via Git Bash ; reste à la rejouer sur un hôte Linux.
3. ~~Faire tourner la migration 0063 sur une copie de base et contrôler le catalogue.~~ **Fait** (application sur cluster neuf, rejouée deux fois). La copie d'une base **représentative avec grants historiques** reste à faire avec un dump client réel.
4. Effectuer un test adversarial de RLS avec sessions concurrentes, pooling de connexions et changement de contexte sujet. **Fait (v0.6.6, SEC-02)** pour la persistance API : `test_forged_gucs_do_not_change_report_store_context`, `test_pooled_connection_reuse_cannot_carry_a_forged_identity`, `test_compromised_service_roles_cannot_read_registry_or_bind_identity` (migration 0066, `session_user`). Les policies Crowd gardent le GUC et restent hors périmètre.
5. Réaliser un audit indépendant de la frontière d'identité multi-tenant. Le GUC `polyrisk.subject_id` reste modifiable par un service qui peut exécuter du SQL ; il protège des oublis de filtres, pas de la compromission totale d'un service partagé. **Non fait : audit externe requis** ; le modèle `session_user` 0066 est couvert par les tests, la preuve RDS IAM réelle reste à faire.
6. Auditer le fournisseur de clés, l'effacement cryptographique réel, les sauvegardes, les journaux, les métriques et les dumps. **Partiellement fait** : la purge en base et la non-résurrection par restauration sont prouvées ; KMS/HSM (DB-06), stockage WORM (DB-05), journaux et métriques restent ouverts.

## 6. Décision de mise en service

- **Noyau Python :** 177 tests déterministes verts, 0 skip ; 2 propriétés Hypothesis réellement exécutées.
- **Sécurité Crowd :** le SQL est exécuté et vert sur PostgreSQL 16.4, y compris la matrice de privilèges après 0063.
- **Données personnelles :** purge en cascade et restauration sans résurrection vérifiées ; la destruction cryptographique réelle (HSM) reste hors périmètre.
- **Production :** NO-GO. Blocages restants : KMS/HSM (DB-06), stockage WORM (DB-05), audit indépendant d'identité multi-tenant, pooling, CI Linux distante, portes G0/G1/G2.

Cette livraison est un correctif technique substantiel, pas une certification de sécurité ni une autorisation de lancer le produit.
