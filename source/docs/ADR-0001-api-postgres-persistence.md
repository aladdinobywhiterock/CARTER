# ADR-0001 — Contrat de persistance PostgreSQL des rapports API

- Statut : décision technique retenue ; adaptateur et autorité d'authentification implémentés (0064, 0065), contexte RLS non forgeable lié à `session_user` (0066, SEC-02)
- Date : 2026-12-16
- Périmètre : API POLYRISK v1, rapports et provenance
- Sécurité : strictement analytique / lecture seule vis-à-vis des comptes et marchés

## 1. Décision de ne pas faire

L'API ne doit pas écrire dans PostgreSQL en convertissant arbitrairement les chaînes JWT `tenant` et `subject` en UUID, ni en inventant un `env_id`. Un hash déterministe n'est pas une identité relationnelle et ne remplace pas une autorisation DB.

Le schéma existant contient :
- `private.subject(id uuid, ...)` ;
- `private.risk_report(id uuid, subject_id uuid, as_of, horizon, formula_version, input_hash, quality_status, results)` ;
- `private.risk_report_provenance(report_id, env_id bigint, normalized_input_hash, draw_count, rng_seed, horizon, tolerance_regime, review_status, data_snapshot_manifest)` ;
- `private.report_input(report_id, kind, ref_id)` ;
- `market.compute_env(id bigint, env_hash unique, code_commit, container_digest, dependency_lock_hash, versions...)`.

L'API actuelle est incompatible sans couche d'identité/environnement : `Principal.tenant` et `Principal.subject` sont des chaînes, `ReportResponse.report_id` et `score_id` sont des chaînes, et `environment_id` est une chaîne. `ReportStore` est un dictionnaire mémoire.

## 2. Contrat d'identité obligatoire

Un adaptateur doit recevoir un contexte authentifié résolu par une source d'identité de confiance :
- `tenant_id` : identifiant stable de tenant, résolu depuis l'émetteur d'identité / registre d'accès, jamais depuis une conversion libre du claim ;
- `subject_id` : UUID existant dans `private.subject`, associé au tenant par un registre d'identité explicite ;
- `env_id` : identifiant `market.compute_env.id` correspondant exactement à l'empreinte du binaire, du commit, du lockfile et des versions de calcul.

Le registre est maintenant défini par la migration `0064_api_tenant_identity_registry.sql` : `private.tenant` conserve la paire opaque `(issuer, external_tenant)` et `private.tenant_subject` lie `(tenant_id, issuer_subject)` à un UUID interne `private.subject.id`. Les valeurs externes restent des chaînes opaques ; aucune conversion/hash en UUID n'est autorisée. Les liaisons sont révocables sans effacer l'historique. La migration n'accorde aucun droit de lecture aux rôles API : l'adaptateur ne doit pas interroger directement ces tables tant qu'un résolveur d'identité de confiance, séparé du rôle de stockage des rapports, n'est pas en place. Ce découplage évite de traiter un claim JWT comme preuve d'identité DB.

Si le modèle métier décide qu'un sujet est global et qu'il n'existe pas de tenant, documenter explicitement cette décision et revoir l'isolation actuelle plutôt que d'ajouter un mapping artificiel.

## 3. Mapping de stockage

| API | PostgreSQL | Règle |
|---|---|---|
| `report_id` | `private.risk_report.id` | UUID généré par DB ; API sérialise UUID en chaîne |
| `subject` JWT | `private.subject.id` | Résolution via registre d'identité autorisé |
| `tenant` JWT | liaison tenant-subject | Vérification DB, pas simple filtre applicatif |
| `as_of` | `risk_report.as_of` | Timestamp timezone-aware |
| `horizon` | `risk_report.horizon` et provenance | Même valeur, vérifiée |
| `formula_version` | `risk_report.formula_version` | Version du noyau effectivement exécuté |
| `input_hash` | `risk_report.input_hash` | SHA-256 canonique du payload validé |
| `status` | `risk_report.quality_status` | Mapping exhaustif et testé ; ne pas rabattre stale/repaired sur validated |
| `metrics` + enveloppe | `risk_report.results` JSONB | JSON canonique sans secret ni donnée inutile |
| `environment_id` | `risk_report_provenance.env_id` | FK vers compute_env résolu par empreinte exacte |
| manifeste d'entrée | `risk_report_provenance.data_snapshot_manifest` + `report_input` | Manifeste complet et références typées |

Le `score_id` API est un identifiant dérivé de hash, pas une clé primaire du schéma SQL. Il doit rester un alias de compatibilité dérivé de `report_id` ou être stocké explicitement dans un index dédié avec unicité et portée définies. Ne pas le confondre avec `risk_report.id`.

Le hash de déduplication actuel est calculé à partir du payload et la contrainte SQL est `(subject_id, as_of, formula_version, input_hash)`. L'API et PostgreSQL doivent appliquer exactement la même clé, incluant `as_of`, et traiter les conflits par `INSERT ... ON CONFLICT` suivi d'une relecture autorisée.

## 4. Transaction atomique

Une création de rapport doit être une seule transaction :
1. Obtenir une connexion depuis le pool et commencer la transaction.
2. Résoudre et vérifier le contexte tenant/sujet avec des fonctions DB ou une identité DB de confiance.
3. Résoudre `env_id` via l'empreinte de l'environnement ; refuser si aucun environnement exact n'est enregistré.
4. Insérer `risk_report` avec la clé de déduplication SQL ; en cas de conflit, relire le rapport existant dans le même périmètre autorisé.
5. Insérer `risk_report_provenance` et toutes les lignes `report_input`.
6. Commit ; ne renvoyer le rapport qu'après commit confirmé.

Toute erreur de provenance doit rollback le rapport. Pas de fallback silencieux vers `ReportStore`.

## 5. Frontière de sécurité

- Toutes les lectures sont limitées par tenant ET subject, y compris les routes audit par score.
- Le rôle applicatif ne reçoit pas de SELECT global sur les tables privées.
- RLS et/ou fonctions SECURITY DEFINER étroites appliquent le périmètre ; les privilèges d'exécution et search_path sont durcis.
- Ne pas considérer une GUC fournie par le même rôle applicatif comme une identité forte sans menace explicitement traitée.
- SEC-02 (migration 0066) : l'identité RLS de la persistance API est dérivée de `session_user` (rôle de connexion authentifié par PostgreSQL / RDS IAM Auth), lié à un couple `(tenant, sujet)` dans `private.api_db_principal`. Un service qui exécute du SQL peut toujours poser `polyrisk.tenant_id`/`polyrisk.subject_id`, mais les policies `report_store_*` ignorent ces GUC. Un rôle de connexion = une identité ; un rôle compromis ne peut pas changer de tenant/sujet.
- Les rapports et leur provenance restent append-only conformément aux triggers de rétention.
- L'API ne reçoit aucun accès d'écriture sur les tables de marché, les comptes externes, les ordres, les transactions, les signatures ou les transferts.

## 6. Tests d'acceptation bloquants

Exécuter sous PostgreSQL 16 réel, sans skip :
1. Création puis relecture après redémarrage du processus.
2. Deux workers / deux instances retrouvent le même rapport.
3. Deux insertions concurrentes du même input produisent un seul rapport.
4. Même UUID subject dans un autre tenant : refus / 404.
5. Autre subject du même tenant : refus / 404.
6. Accès audit avec score_id appartenant à un autre sujet : 404 sans fuite.
7. Échec d'insertion provenance ou report_input : rollback total.
8. UPDATE/DELETE refusés par les triggers et privilèges.
9. Environnement inconnu ou empreinte différente : échec fermé.
10. Absence de configuration PostgreSQL en mode production : démarrage ou readiness refusé ; jamais de fallback mémoire.
11. Les tests de routes confirment l'absence persistante de toute route d'ordre, signature, dépôt, retrait, transfert ou exécution.

## 7. Séquencement de réalisation

1. Décider du modèle tenant et créer le registre tenant-subject avec migration et tests RLS.
2. Définir l'enregistrement immuable des environnements de calcul et la procédure de bootstrap.
3. Ajouter le pool PostgreSQL et l'interface `ReportRepository`.
4. Implémenter `PostgresReportRepository` transactionnel.
5. Garder `InMemoryReportRepository` uniquement injectable dans les tests unitaires.
6. Ajouter les tests d'intégration PG16 et les contrôles CI obligatoires.
7. Documenter migration, sauvegarde/restauration, rétention et exploitation.

## 8. Critère de sortie

Le stockage PostgreSQL n'est déclaré opérationnel qu'après réussite de tous les tests ci-dessus dans la CI PG16 et preuve de configuration réelle de l'environnement. Les tests SEC-02 (`test_api_report_store.py`, `test_non_superuser_owner.py`, `test_persistence_adr_contract.py`) prouvent le modèle `session_user` sur PG16 local ; la preuve d'authentification RDS IAM réelle reste à faire lors du déploiement AWS.
