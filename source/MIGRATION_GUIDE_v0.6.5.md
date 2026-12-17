# Guide de migration POLYRISK v0.6.5

## Avertissement

La migration 0063 modifie les ACL du schéma Crowd. Elle doit être répétée d'abord sur une copie récente de la base réelle. Ne pas l'appliquer directement en production sans sauvegarde vérifiée, fenêtre de maintenance, contrôle des rôles et test de restauration.

## 1. Préflight obligatoire

1. Vérifier la version PostgreSQL (cible : 16).
2. Vérifier que les extensions et objets de v0.6 requis sont présents : schémas `market` et `private`, tables `subject`, `forecaster`, `forecast_batch`, `forecast_assignment`, `batch_anchor`, `forecast`, `forecast_score`, `forecaster_score_history` et fonctions Crowd de 0062.
3. Vérifier l'existence des rôles `polyrisk_owner` (ou rôle propriétaire effectif), `polyrisk_forecast_api`, `polyrisk_batch_operator`, `polyrisk_scorer`.
4. Exporter les ACL et policies avant modification (`\dp`, `\df+`, `pg_policies`, `information_schema.role_table_grants`, `role_column_grants`).
5. Sauvegarder et restaurer cette sauvegarde dans un environnement de répétition ; vérifier la restauration avant d'appliquer la migration.

## 2. Cas A — installation neuve

1. Créer le propriétaire des objets applicatifs comme rôle `NOLOGIN`, `NOSUPERUSER`.
2. Appliquer `schema/schema_v0.6.sql` sous ce propriétaire.
3. Appliquer `schema/roles_v0.6.sql` sous le même propriétaire avec le privilège de créer les rôles `NOLOGIN` prescrits.
4. La matrice cible est incluse dans `roles_v0.6.sql`. Appliquer 0063 reste possible comme réconciliation ACL après bootstrap, mais n'est pas un substitut à l'installation ordonnée.
5. Exécuter la suite complète avec PostgreSQL obligatoire :

```bash
POLYRISK_REQUIRE_POSTGRES=1 ./scripts/validate.sh
```

## 3. Cas B — base qui a déjà appliqué 0062

Appliquer **uniquement** `schema/migrations/0063_crowd_column_privilege_minimisation.sql` après la sauvegarde et le test de répétition.

```bash
psql "$DATABASE_URL" -v ON_ERROR_STOP=1 \
  -f schema/migrations/0063_crowd_column_privilege_minimisation.sql
```

L'exécution doit être effectuée comme propriétaire des objets ou après `SET ROLE` vers ce propriétaire. La migration vérifie les objets et rôles requis, est transactionnelle et peut être rejouée.

## 4. Cas C — migration 0062 déjà journalisée avec checksum

Ne pas modifier/réexécuter la migration 0062 historique. Conserver son fichier et son checksum tels qu'ils ont été appliqués. La version 0063 est une migration additive conçue pour supprimer les droits de colonnes résiduels et réattribuer la matrice minimale.

Si votre outil de migration détecte un checksum modifié de 0062 dans ce paquet, ne remplacez pas silencieusement le fichier historique : restaurez l'artefact 0062 utilisé lors du déploiement, puis appliquez 0063 avec le gestionnaire de migrations.

## 5. Vérifications post-migration

Exécuter les tests `tests/integration/test_migration_0063.py`, `tests/integration/test_roles.py` et l'ensemble des tests PostgreSQL en mode strict. Contrôler aussi les privilèges effectifs via `has_table_privilege()` et `has_column_privilege()` pour `polyrisk_forecast_api`, `polyrisk_batch_operator` et `polyrisk_scorer`.

Attendus :

- aucun SELECT direct API ou batch_operator sur `private.forecast` ;
- aucun SELECT scorer sur `thesis_cipher`, `falsifiers_cipher`, `payload_key_id` ;
- aucun rôle Crowd applicatif ne lit `private.subject` ;
- le scorer lit `p` uniquement sur les lots révélés/scorés ;
- l'API voit seulement ses assignations de sujet ;
- l'opérateur ne peut pas écrire `responded` ou `responded_at` ;
- une assignation insérée ne peut pas être déclarée répondue avant une prévision effectivement scellée.

## 6. Rollback

La migration est transactionnelle : en cas d'erreur pendant son exécution, PostgreSQL annule la transaction. Après un commit réussi, ne pas inventer de rollback générique qui réintroduirait des privilèges historiques trop larges. En cas d'incident, appliquer un correctif ACL versionné après revue, ou restaurer le snapshot de base pré-migration selon le plan de reprise validé.

## 7. Limite d'identité RLS

Les policies Crowd s'appuient sur `polyrisk.subject_id`, un GUC de session. Ce mécanisme évite les oublis de filtre dans les requêtes applicatives mais ne résiste pas à la compromission complète d'un service partagé capable de définir ce GUC. Pour la persistance des rapports API, SEC-02 (migration 0066) remplace ce GUC par une identité dérivée de `session_user` ; la mise en service multi-tenant exige un rôle de connexion par identité (RDS IAM Auth) enregistré dans `private.api_db_principal`.

## 8. Persistance des rapports API (migrations 0064, 0065 et 0066, ADR-0001)

ADR-0001 fixe le contrat. L'API n'écrit pas dans PostgreSQL en convertissant les chaînes JWT en UUID : elle résout le contexte par le registre `private.tenant` / `private.tenant_subject` (migration 0064), puis écrit rapport, provenance et références d'entrée dans les tables existantes (`private.risk_report`, `private.risk_report_provenance`, `private.report_input`).

### Migration 0065

Appliquée après 0064 :

```bash
psql "$DATABASE_URL" -v ON_ERROR_STOP=1 -f schema/migrations/0064_api_tenant_identity_registry.sql
psql "$DATABASE_URL" -v ON_ERROR_STOP=1 -f schema/migrations/0065_api_report_store.sql
psql "$DATABASE_URL" -v ON_ERROR_STOP=1 -f schema/migrations/0066_api_db_identity.sql
psql "$DATABASE_URL" -v ON_ERROR_STOP=1 -f schema/migrations/0067_worm_object_lock.sql
```

Elle est additive et rejouable. Contenu :

- `private.risk_report.tenant_id` (FK `private.tenant`) et `tenant_id` inclus dans l'index de déduplication : un même sujet lié à deux locataires ne peut pas lire le rapport de l'autre ;
- `private.risk_report.score_id` conservé explicitement (alias API, unique par tenant/sujet) ;
- fonction `private.resolve_api_identity(issuer, tenant_externe, sujet_externe)` `SECURITY DEFINER`, `search_path` figé, qui refuse tenant/liaison révoqués, sujet effacé, clé détruite ou rétention échue ;
- rôle `polyrisk_identity_resolver` : seul à appeler le résolveur, aucun accès aux tables de rapports ;
- rôle `polyrisk_report_store` : INSERT/SELECT sur les trois tables de rapports, SELECT sur `market.compute_env`, aucune lecture du registre ni du sujet, aucun UPDATE/DELETE ;
- RLS par sujet **et** locataire sur `risk_report`, `risk_report_provenance`, `report_input` ; les policies `engine_write` préservent l'accès de `polyrisk_engine` aux rapports sans sujet (`subject_id IS NULL`, rapports hypothétiques).

### Migration 0066 (SEC-02)

Additive, appliquée après 0065 sous le propriétaire des objets :

- `private.api_db_principal(role_name PK, tenant_id, subject_id, revoked_at)` : lie un rôle de connexion (`session_user`) à une identité ; `ENABLE ROW LEVEL SECURITY`, aucun droit pour `PUBLIC`, `polyrisk_report_store` ni `polyrisk_identity_resolver`.
- `private.resolve_api_identity_for_session(issuer, tenant_externe, sujet_externe)` (`SECURITY DEFINER`) : n'accepte que l'identité liée à `session_user`, refuse principal/tenant/liaison révoqués, sujet effacé, clé détruite ou rétention échue ; seul `polyrisk_identity_resolver` l'exécute. L'ancien `resolve_api_identity` lui est retiré.
- Policies `report_store_read`/`report_store_write` réécrites sur `private.current_db_tenant()`/`private.current_db_subject()` (dérivées de `session_user`) au lieu des GUC `polyrisk.*`, qui sont désormais ignorés pour ce rôle.

Un rôle de connexion = un couple (tenant, sujet). En production, le rôle de connexion est authentifié par RDS et adossé à RDS IAM Auth ; le registre `private.api_db_principal` est administré par le propriétaire. Un compte membre des rôles de stockage mais absent du registre obtient `403 identity_not_registered`.

### Migration 0067 (DB-05 — WORM)

Additive, appliquée après 0066 sous le propriétaire des objets :

- `private.worm_entry` : une ligne par objet déposé dans un bucket S3 verrouillé (mode `COMPLIANCE` uniquement), avec `bucket`, `object_key`, `object_version_id`, `content_hash`, `manifest_hash`, `retain_until`, `locked_at`, `prev_hash`, `entry_hash`. Chaîne de preuve SHA-256 calculée par trigger (`worm_entry_chain_guard`), sérialisée par verrou consultatif par rapport. Un trigger refuse tout `UPDATE` et toute suppression avant `retain_until` ET avant effacement/échéance du sujet (`worm_entry_immutable`). RLS sur `private.current_db_subject()`/`current_db_tenant()` ; le rôle de stockage n'a que `SELECT` et `INSERT` (colonnes de preuve).
- `private.verify_worm_chain(report_id)` recalcule la chaîne (`SECURITY INVOKER`, la RLS s'applique) : `ok = false` en cas d'altération ou d'entrée manquante.
- `adapters/worm_store.py` : la couche de déploiement dépose l'objet S3 puis appelle `record_worm_object(...)` avec l'identifiant de version rendu par S3.

La base ne déplace pas l'objet : la garantie « ne peut pas être modifié/supprimé » vient d'Object Lock COMPLIANCE côté S3 ; la base garantit la preuve, l'immuabilité de l'enregistrement et la détection d'altération.

### Activation côté API

La persistance est opt-in en développement, obligatoire en production :

```bash
export POLYRISK_REPORT_STORE_DSN='host=... dbname=... user=... password=...'
export POLYRISK_ENV=production        # sans DSN : refus de démarrage
```

Le compte de connexion doit être membre de `polyrisk_identity_resolver` et `polyrisk_report_store`, et enregistré dans `private.api_db_principal` pour le couple (tenant, sujet) servi. L'adaptateur (`adapters/report_store.py`) ouvre le pool, endosse chaque rôle `LOCAL` à la transaction, résout l'identité via `resolve_api_identity_for_session`, vérifie l'empreinte d'environnement, puis écrit les trois tables dans une seule transaction. `ON CONFLICT DO NOTHING` + relecture assure la déduplication entre workers.

### Identité et environnement

- Le registre doit être peuplé par une source d'identité de confiance (hors périmètre de cette migration) : `private.tenant(issuer, external_tenant)` et `private.tenant_subject(tenant_id, subject_id, issuer_subject)` rattachés à un `private.subject` existant.
- L'empreinte de calcul (`POLYRISK_CODE_COMMIT`, versions Python/NumPy/SciPy, digest conteneur, hash lockfile, BLAS, RNG) est comparée à `market.compute_env` ; une empreinte absente ou différente renvoie `503 environment_unregistered`. Aucun `env_id` n'est inventé.
- Le `report_id` API est l'UUID PostgreSQL ; le `score_id` reste l'alias dérivé du hash.

### Limites qui restent ouvertes

- L'identité de la persistance API est liée à `session_user` (migration 0066) : un service compromis qui exécute du SQL ne peut pas changer de tenant/sujet via un GUC. La preuve d'authentification RDS IAM réelle reste à faire au déploiement AWS. Les policies Crowd (prévisions) gardent le GUC `polyrisk.subject_id` et restent hors du périmètre SEC-02.
- La provenance est limitée aux `source_snapshot_id` fournis par le contrat API (`kind = market_snapshot`) ; les références `rules_version`, `market_terms_version`, etc. ne sont pas transmises par l'API actuelle.
- La redirection du regroupement multi-tenant du registre, la politique de rétention des rapports API et l'effacement par sujet restent à traiter avec la privacy (le rattachement à `private.subject` rend le rapport supprimable en cascade après effacement du sujet).
- KMS (DB-06) : le code PS256 et l'anneau de `kid` sont livrés et testés ; le provisionnement AWS KMS (clé asymétrique, politique IAM, CloudTrail, rotation opérationnelle) reste à démontrer.
- WORM (DB-05) : migration, adaptateur et preuve en base livrés ; la configuration réelle du bucket S3 (Object Lock COMPLIANCE, versioning, rétention) et le dépôt effectif par la couche de déploiement restent à démontrer.
- G0/G1/G2 : critères et états dans `QUALIFICATION_GATES_v0.6.6.md` ; décisions non signées, production NO-GO.

### Preuves AWS à collecter après déploiement

`scripts/aws_evidence.py` produit le rapport json des preuves attendues (KMS
`SIGN_VERIFY`, clé publique, CloudTrail, versioning/Object Lock COMPLIANCE,
sonde de suppression, `rds_iam`, principal enregistré) ; il refuse de produire
un rapport sans identifiants AWS. Le rapport est ensuite joint à
`QUALIFICATION_GATES_v0.6.6.md` pour clore les lignes `EN ATTENTE`.
