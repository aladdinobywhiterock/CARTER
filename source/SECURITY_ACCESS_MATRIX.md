# POLYRISK v0.6.5 — matrice des accès DB Crowd

Cette matrice décrit la cible déclarée par `schema/roles_v0.6.sql`, puis réconciliée pour les bases existantes par `schema/migrations/0062_crowd_access_and_assignment_integrity.sql` et `schema/migrations/0063_crowd_column_privilege_minimisation.sql`.

**Statut :** cette cible est vérifiée par exécution sur PostgreSQL 16.4 (`POLYRISK_REQUIRE_POSTGRES=1`, 101 tests d'intégration verts, 0 skip), sur Windows et sous Ubuntu 24.04. Les assertions portent sur `has_table_privilege`/`has_column_privilege` et sur des refus observés, pas sur une lecture du script.

| Rôle | Métadonnées lot | Assignations | Prévisions | Identité / contenu sensible | Ancrage | Opérations permises |
|---|---|---|---|---|---|---|
| `polyrisk_forecast_api` | SELECT | SELECT filtré au forecaster du sujet courant par RLS | aucun accès direct | aucun SELECT sur `subject`, `forecaster`, `forecast` | aucun accès | lecture de statut de lot et soumission par `private.submit_forecast()` ; aucun DML direct sur prévision |
| `polyrisk_batch_operator` | SELECT/INSERT ; UPDATE limité aux transitions autorisées | SELECT/INSERT ; UPDATE limité à `nonresponse_code` | aucun accès | aucun SELECT sur `subject`, `forecaster` ou payload de prévision | SELECT/INSERT | gérer assignations, non-réponses et cycle du lot ; ne peut définir `responded`/`responded_at` |
| `polyrisk_scorer` | SELECT sur colonnes de métadonnées | SELECT après révélation via RLS | SELECT limité aux colonnes techniques de scoring après révélation | aucun SELECT sur `subject`; seulement `forecaster.id`, `created_at`, `verified_at`; aucun accès aux champs chiffrés ou aux clés payload | aucun accès | lire prévisions révélées/scorées et ajouter scores/historique |
| `polyrisk_privacy` | métadonnées nécessaires | données rattachées au sujet selon procédure | aucun accès au payload en clair | traitement d'effacement selon autorisations dédiées | selon politique d'effacement | purge et orchestration de destruction des clés après validation |
| propriétaire de schéma / migration | administration | administration | administration | administration | administration | bootstrap/migration seulement ; jamais utilisé par un service applicatif |

## Portée de la migration 0063

Un `REVOKE ALL` au niveau table ne révoque pas les privilèges qui auraient été accordés séparément au niveau colonne. La migration 0063 exécute donc les deux opérations :

1. révocation des privilèges table historiques ;
2. révocation `ALL (colonnes)` des colonnes connues sur les tables sensibles ;
3. réattribution des droits minimums au rôle attendu.

Le scorer conserve uniquement les colonnes `id`, `batch_id`, `forecaster_id`, `market_id`, `p`, `p_market`, `p_market_snapshot_id`, `submitted_at`, `receipt_hash` et `supersedes` sur `private.forecast`. Il ne peut pas lire `thesis_cipher`, `falsifiers_cipher` ou `payload_key_id`.

Le contrôle `forecaster_is_current_subject()` exige désormais : forecaster relié au sujet de session, sujet non effacé, clé non détruite et date de rétention future. L'API ne dispose d'aucun accès SQL direct au contenu des prévisions ; elle passe par la fonction de soumission qui renvoie un reçu minimal.

## Garde-fous et limites

- Les politiques RLS filtrent les assignations API au sujet courant et les lignes de prévision/assignation scorer aux lots `revealed`/`scored`.
- Le trigger d'insertion remet systématiquement `responded=false` et `responded_at=NULL`. Seule une prévision effectivement insérée peut marquer l'assignation comme répondue.
- Les fonctions sensibles ont un `search_path` fermé ; les droits EXECUTE sont révoqués puis réattribués aux seuls rôles nécessaires.
- Les rôles applicatifs sont distincts et `NOLOGIN`; des comptes de service peuvent en recevoir l'adhésion, mais pas le rôle propriétaire.

### Limite d'identité par GUC

Le contexte `polyrisk.subject_id` est un GUC de session défini par le service. Un rôle SQL qui peut l'écrire peut changer sa valeur. Les policies protègent contre les oublis de filtre et les erreurs applicatives ; elles ne protègent pas contre la compromission complète d'un service partagé capable de choisir l'identité. Avant une bêta multi-tenant à menace élevée, mettre en place une identité DB/proxy cryptographiquement vérifiable ou isoler les connexions/tenants.

**Persistance API (SEC-02, migration 0066)** : les policies `report_store_*` ne lisent plus ce GUC. Le contexte vient de `session_user` (rôle de connexion authentifié par PostgreSQL), lié à un couple (tenant, sujet) dans `private.api_db_principal` ; un compte non enregistré ou révoqué obtient `403 identity_not_registered`. Un GUC `polyrisk.tenant_id`/`polyrisk.subject_id` forgé est ignoré pour ce rôle. Un rôle de connexion = une identité ; la preuve d'authentification RDS IAM réelle reste à faire au déploiement.

## Tests d'intégration à exécuter sur PostgreSQL 16

- `tests/integration/test_roles.py`
- `tests/integration/test_migration_0062.py`
- `tests/integration/test_migration_0063.py`
- `tests/integration/test_non_superuser_owner.py`
- suite complète `tests/integration`

Commande obligatoire :

```bash
POLYRISK_REQUIRE_POSTGRES=1 ./scripts/validate.sh
```

Une collecte de tests ou une série de skips ne prouve pas la sécurité SQL.

**Statut au 12/12/2026 :** le run PostgreSQL 16 sans skip a eu lieu. 101 tests d'intégration
passent (0 échec, 0 ignoré) sur Windows et sur Ubuntu 24.04, suite complète 278 passed. La
matrice ci-dessus est donc vérifiée par assertion, et non par lecture de code.

Ce qui reste hors de cette preuve : pour la persistance API, GUC ignoré (0066) et pooling exercé dans `test_pooled_connection_reuse_cannot_carry_a_forged_identity` ; pour les policies Crowd (prévisions), le GUC `polyrisk.subject_id` reste modifiable par un service capable d'exécuter du SQL ; aucun pooler externe (PgBouncer/RDS Proxy) n'a été testé ; la destruction cryptographique réelle dépend de KMS/HSM (DB-06).
