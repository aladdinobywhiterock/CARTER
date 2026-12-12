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

Les policies s'appuient sur `polyrisk.subject_id`, un GUC de session. Ce mécanisme évite les oublis de filtre dans les requêtes applicatives mais ne résiste pas à la compromission complète d'un service partagé capable de définir ce GUC. La mise en service multi-tenant exige une identité DB/proxy cryptographiquement vérifiable ou une isolation des connexions/tenants.
