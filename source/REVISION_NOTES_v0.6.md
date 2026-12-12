# POLYRISK v0.6 — notes de révision

Base : patch v0.5 (archive reçue). Détail des 15 défauts corrigés : spec Annexe C.

Contenu : `POLYRISK_SPEC_v0.6.md`, `polyrisk/formulas/` (module pur + 6 sous-modules), `schema/schema_v0.6.sql`,
`schema/roles_v0.6.sql`, `tests/golden` (147), `tests/integration` (75, PostgreSQL 16).

Lancer : `pip install numpy scipy pytest hypothesis` puis `pytest -q tests/golden`.
Tests d'intégration : PostgreSQL 16 (`POLYRISK_PGBIN`, défaut `/usr/lib/postgresql/16/bin`) et exécution en root
(cluster jetable sous l'utilisateur `nobody`) ; ignorés sinon. `POLYRISK_SCHEMA=schema/schema_v0.5.sql` rejoue la suite sur l'ancien schéma.

Non validé : voir Annexe C, « Ce qui n'est PAS validé ».
