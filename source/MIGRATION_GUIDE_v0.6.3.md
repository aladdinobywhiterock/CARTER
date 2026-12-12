# Guide de migration POLYRISK v0.6 → v0.6.3

## Avant toute exécution

- Ne pas migrer une base de production directement.
- Effectuer sauvegarde vérifiée et restauration sur clone isolé.
- Inspecter les propriétaires des schémas `market`/`private`, des tables Crowd et des fonctions trigger.
- Vérifier les rôles présents et les grants existants.
- Exécuter d'abord les tests complets sur PostgreSQL 16.

## Base neuve

1. Créer un rôle propriétaire non-superutilisateur doté des droits de création d'extensions nécessaires et `CREATEROLE` uniquement lors du bootstrap.
2. `SET ROLE` vers ce propriétaire.
3. Exécuter `schema/schema_v0.6.sql`.
4. Exécuter `schema/roles_v0.6.sql` avec le même propriétaire ; les `ALTER DEFAULT PRIVILEGES` ne s'appliquent qu'aux objets créés par ce rôle.
5. Exécuter les tests `tests/integration` en mode strict.
6. Retirer le droit `CREATEROLE` si le modèle d'exploitation le permet et séparer le compte de migration des comptes applicatifs.

## Base v0.6 existante

1. Faire un snapshot et tester une restauration.
2. Vérifier les assignations incohérentes : `responded AND nonresponse_code IS NOT NULL`. La migration s'arrête si elle en trouve ; corriger les lignes après revue, ne pas effacer l'information sans journal d'audit.
3. Se connecter comme propriétaire des objets (ou `SET ROLE` vers lui). Le rôle exécutant doit pouvoir créer le rôle `polyrisk_batch_operator` si absent ; sinon le faire préalablement par DBA.
4. Exécuter `schema/migrations/0062_crowd_access_and_assignment_integrity.sql`.
5. Vérifier les grants effectifs (`\dp private.forecast*`, `\df+ private.*`) et les RLS policies (`pg_policies`).
6. Exécuter `POLYRISK_REQUIRE_POSTGRES=1 ./scripts/validate.sh`.

## Reprise après incident

Aucun rollback SQL générique n'est fourni : les changements de privilèges et d'état RLS sont sensibles aux anciens grants et politiques. Si la migration échoue, restaurer le snapshot validé plutôt que tenter un rollback improvisé. Une procédure de rollback dédiée doit être écrite après répétition sur un clone représentatif.

## Limites

La migration 0062 durcit les droits et l'invariant de réponse ; elle ne crée pas les services applicatifs. Le filtrage RLS basé sur un GUC est une protection contre les bugs de filtrage, pas contre une compromission du service capable de changer la valeur du GUC. Cette limite doit être résolue avant un déploiement multi-tenant à haute assurance.
