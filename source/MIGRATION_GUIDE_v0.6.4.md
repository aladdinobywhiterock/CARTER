# Guide de migration POLYRISK v0.6.3 → v0.6.4

## Avertissement

Ne pas exécuter directement en production. La migration est transactionnelle et rejouable par conception, mais elle doit d'abord être répétée sur un clone fidèle avec PostgreSQL 16. Aucune preuve runtime PG16 n'est incluse dans cette livraison.

## Changement clé

La soumission Crowd passe par `private.submit_forecast()` : le rôle `polyrisk_forecast_api` perd l'accès DML direct à `private.forecast`. L'ancien INSERT policy direct est supprimé. Le rôle `polyrisk_scorer` perd la lecture complète de `private.forecaster` et ne reçoit que `id`, `created_at`, `verified_at`.

## Procédure

1. Faire un backup cohérent et effectuer un test de restauration.
2. Créer un clone isolé de la base réelle.
3. Vérifier propriétaire des schémas/tables/fonctions et rôles existants.
4. Se connecter comme propriétaire des objets ou faire `SET ROLE` vers lui.
5. Rejouer `schema/migrations/0062_crowd_access_and_assignment_integrity.sql` sur le clone.
6. Vérifier que les grants historiques de colonnes sensibles (`subject_id`, `handle_hmac`, `handle_hmac_key_id`, `handle_cipher`, `cipher_key_id`) ont été révoqués.
7. Contrôler les privilèges avec `\dp private.forecast*`, `\dp private.forecaster`, `\df+ private.submit_forecast` et `pg_policies`.
8. Vérifier que `polyrisk_forecast_api` ne possède aucun SELECT/INSERT/UPDATE/DELETE direct sur `private.forecast`.
9. Vérifier que le scorer ne possède que les privilèges de colonne minimaux sur `private.forecaster`.
10. Exécuter `POLYRISK_REQUIRE_POSTGRES=1 ./scripts/validate.sh`.
11. Comparer les résultats au jeu de tests attendu et faire approuver la migration par le responsable DB/sécurité.

## Nouvelle installation

1. Créer le propriétaire de schéma non-superutilisateur.
2. Appliquer `schema/schema_v0.6.sql` sous `SET ROLE` propriétaire.
3. Appliquer `schema/roles_v0.6.sql` sous le même rôle.
4. Contrôler `submit_forecast()` et les grants effectifs.
5. Exécuter la suite PG16 en mode strict avant de connecter l'application.

## Limite d'identité

Le GUC `polyrisk.subject_id` est modifiable par un service applicatif autorisé. Il n'est pas résistant à la compromission totale d'un service partagé. Avant toute exploitation multi-tenant à forte assurance, utiliser une identité DB/proxy non forgeable ou une isolation par locataire, puis ajouter les tests associés.

## Rollback

Pas de rollback générique inclus. En cas d'échec sur le clone, restaurer le backup de test et diagnostiquer ; ne pas improviser des GRANT/REVOKE inverse en production.
