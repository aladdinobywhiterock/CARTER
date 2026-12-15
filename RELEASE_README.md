# POLYRISK v0.6.5 — package corrigé et preuves de validation

Ce paquet contient :
- `source/` : code Python, schémas SQL, migration 0063, tests et documentation ;
- `.github/workflows/ci.yml` : CI GitHub Actions, à la racine car GitHub n'exécute que ce chemin ;
- `dist/` : wheel Python et source distribution (sdist) ;
- `SHA256SUMS.txt` : empreintes des artefacts de livraison et de la migration.

## Installation du wheel

```bash
python -m pip install dist/polyrisk_core-0.6.5-py3-none-any.whl
```

## Reproduction des tests

Installer les dépendances de test du projet, puis depuis `source/` :

```bash
python -m pip install -e '.[test]'
POLYRISK_REQUIRE_POSTGRES=1 ./scripts/validate.sh
```

Le mode strict exige PostgreSQL 16 et échoue si ses outils serveur ne sont pas disponibles.

## Migration base existante

Lire impérativement `source/MIGRATION_GUIDE_v0.6.5.md`. La migration `0063_crowd_column_privilege_minimisation.sql` est à exécuter selon le chemin de migration adapté à l'historique réel de la base. Faire une sauvegarde et tester sur clone avant production.

## État de validation (15 décembre 2026)

- 278 tests Python réussis, 0 échec, 0 ignoré, sous `POLYRISK_REQUIRE_POSTGRES=1` et
  `scripts/validate.sh` (6/6), dont les 101 tests d'intégration PostgreSQL 16.
- 2 propriétés Hypothesis réellement exécutées (pytest 9.1.1, Hypothesis 6.170.9), sans shim.
- PostgreSQL 16.4 : `schema_v0.6.sql`, `roles_v0.6.sql` puis migration `0063` appliqués sur base neuve par un propriétaire non-superutilisateur ; migration 0063 rejouable.
- Concurrence multi-session réelle (8 scénarios) : double soumission simultanée, course
  non-réponse/prévision, course soumission/clôture à trois décalages, double ancrage, et
  isolation RLS de six sessions parallèles.
- `pg_dump`/`pg_restore` aller-retour sur base vierge : schéma, gardes, privilèges et RLS
  restitués ; purge d'un sujet de bout en bout, y compris après restauration d'une
  sauvegarde post-purge (DB-09).
- Portabilité prouvée : le même `scripts/validate.sh` donne 278 passed / 0 skipped sur
  Windows (branche TCP loopback), sur Ubuntu 24.04 réel (branche POSIX, socket Unix,
  `su nobody`) et sur Ubuntu 24.04 avec un utilisateur **non root**, qui est la condition
  réelle d'un runner GitHub. Le runner produit des rapports JUnit que la CI téléverse ; les
  trois exécutions produisent le même jeu de 5 rapports (63 + 62 + 5 + 47 + 101 = 278).
- Le wheel reconstruit a été installé hors du dépôt et importé : version 0.6.5, échantillonneur
  catégoriel conforme, migration 0063 présente dans `data/share/polyrisk/schema/migrations`.
- Livraison reproductible : dépôt git initialisé (`main`), `dist/` versionné, `SHA256SUMS.txt`
  couvre 23 fichiers ; dans un clone propre, 23/23 empreintes concordent puis
  `validate.sh` repasse 278/278.
- CI GitHub Actions : workflow à la racine `.github/workflows/ci.yml` (seul chemin que GitHub
  exécute), `actionlint 1.7.7` + `shellcheck 0.10.0` sans erreur, étapes rejouées à
  l'identique en root et en non-root, Python 3.12 et 3.13, et depuis un **clone réel** en
  non-root : build et 278 tests verts. `source/scripts/validate.sh` est indexé exécutable
  (`100755`) — sans ce bit, la CI échouait sur `Permission denied` avant le premier test.
  Actions épinglées par SHA sur leur runtime node24 (checkout v7.0.1, setup-python v7.1.0,
  upload-artifact v7.0.2) : `actions/runner` v2.339.0 du 2026-12-10 retire le node20
  embarqué (PR #4836), rendant les majeures précédentes inopérantes une fois déployé ; la
  migration prépare donc aussi cette échéance.
- CI GitHub Actions **réellement exécutée** sur `https://github.com/aladdinobywhiterock/CARTER`,
  sur `main` : **cinq runs verts**, chacun avec les deux jobs « Python 3.12 + PostgreSQL 16 »
  et « Python 3.13 + PostgreSQL 16 » (11 étapes), runner `2.338.2`, image `ubuntu-24.04` :
  - run [49540780073](https://github.com/aladdinobywhiterock/CARTER/actions/runs/49540780073),
    commit `69c96fb`, `success` ;
  - run [49542181178](https://github.com/aladdinobywhiterock/CARTER/actions/runs/49542181178),
    commit `1ca0cf2`, `success` ;
  - run [49542971039](https://github.com/aladdinobywhiterock/CARTER/actions/runs/49542971039),
    commit `37d6a4f`, `success` ;
  - run [49549373312](https://github.com/aladdinobywhiterock/CARTER/actions/runs/49549373312),
    commit `641abb0` (commit documentaire listant ces runs), `success` ;
  - run [49550530039](https://github.com/aladdinobywhiterock/CARTER/actions/runs/49550530039),
    commit `a5403c5`, `success` (dernier commit vérifié à la rédaction de ce fichier ; le
    commit qui porte cette mise à jour est lui-même validé par le même workflow).

  Chaque job téléverse un paquet d'artefacts (wheel, sdist, 5 rapports JUnit) ; l'agrégat des
  rapports donne **278 tests, 0 échec, 0 erreur, 0 ignoré sur chacune des deux jambes**, pour
  les dix artefacts (5 runs × 2 versions Python = 10 exécutions complètes du jeu de 278 tests,
  pas 2 780 tests distincts). Les SHA-256 des dix ZIP téléchargés correspondent aux digests
  publiés par GitHub (`validation.remote_ci.runs` dans `RELEASE_MANIFEST.json`). Python 3.13.18
  a été résolu par `setup-python`, PostgreSQL 16.16 était déjà présent sur l'image.
  Le workflow déclare `concurrency: cancel-in-progress` sur `main` : un push pendant un run
  annule ce dernier (cas observé : run `49550432564` sur `f246a77`, annulé par le push de
  `a5403c5` — ce n'est pas un échec de test). Tout push ultérieur sur `main` déclenche le même
  workflow sur le nouveau SHA ; la page
  `https://github.com/aladdinobywhiterock/CARTER/actions` en liste l'historique.
- Non couvert à ce stade : intégration KMS/HSM (DB-06), stockage objet WORM (DB-05),
  migration rejouée sur un dump client réel avec grants historiques, pooling de connexions,
  et mesure de débit/charge.
- Aucun statut de certification production n'est revendiqué. Les portes G0, G1 et G2 restent fermées ; production = NO-GO.

Voir `source/VALIDATION_EVIDENCE_v0.6.5_postgresql.txt` (runtime PostgreSQL),
`source/VALIDATION_EVIDENCE_v0.6.5.txt` (environnement de préparation) et
`source/REMEDIATION_REPORT_v0.6.5.md`.
