# Notes de version POLYRISK v0.6.5

## Correctif sécurité / packaging

- Ajout de la migration `0063_crowd_column_privilege_minimisation.sql`.
- Révocation explicite de tous les privilèges de colonnes (SELECT, INSERT, UPDATE, REFERENCES) hérités sur les tables Crowd sensibles, en plus des privilèges table.
- Grants scorer limités aux colonnes nécessaires au scoring ; suppression des accès aux contenus chiffrés et aux clés de payload.
- Aucun rôle Crowd de service ne reçoit de SELECT sur `private.subject` ; le scorer n'obtient qu'un accès minimal à `private.forecaster`.
- Helper d'autorisation du forecaster renforcé par l'état d'effacement, la date de rétention et la présence de clé active.
- ACL des fonctions de contrôle Crowd réinitialisées puis réattribuées aux rôles attendus.
- Tests d'intégration ajoutés pour droits table/colonne historiques, idempotence, non-réponse non forgeable et expiration du sujet.
- Package porté à la version `0.6.5`, migration incluse dans le wheel.

## Validation

- 278 tests exécutés avec succès, 0 échec, 0 ignoré (PostgreSQL 16.4 strict inclus).
- 2 propriétés Hypothesis réellement exécutées (pytest 9.1.1, Hypothesis 6.170.9), sans shim.
- 101 tests PostgreSQL exécutés et verts : privilèges, RLS, triggers, migrations, concurrence
  multi-session, sauvegarde/restauration et purge d'un sujet.
- Même verdict sur Windows et sur Ubuntu 24.04 réel : le harnais est portable.
- Statut : SQL/RLS/triggers **validés en runtime**. Restent ouverts KMS/HSM (DB-06),
  stockage WORM (DB-05), migration sur dump client réel, pooling, workflow distant.
  Production : NO-GO.
