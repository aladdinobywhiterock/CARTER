# Rapport de remédiation POLYRISK v0.6.4

## Conclusion

Des correctifs concrets ont été appliqués au code, aux scripts SQL, aux tests et à la documentation. La v0.6.4 réduit la surface de privilèges du Crowd et renforce les garde-fous du moteur. Elle ne constitue pas encore une approbation de production : l'exécution PostgreSQL 16 reste un contrôle bloquant et la frontière d'identité RLS fondée sur un GUC n'est pas résistante à la compromission d'un service partagé.

## Résumé des changements

| Domaine | Changement effectif | Vérification locale |
|---|---|---|
| Soumission Crowd | DML direct retiré à `polyrisk_forecast_api`; fonction `submit_forecast()` seule, reçu minimal | Tests statiques réussis ; tests PostgreSQL ajoutés mais non exécutés |
| RLS assignments | Lecture filtrée par sujet courant | Tests PostgreSQL présents ; runtime non exécuté |
| Visibilité scorer | Colonnes `forecaster` limitées à `id`, `created_at`, `verified_at` | Tests statiques réussis ; tests PostgreSQL ajoutés mais non exécutés |
| Batch lifecycle | Tests ajoutés : lot fermé et assignation absente refusés | Runtime PostgreSQL non exécuté |
| Espace d'états ES | Refus des états partiels et validation par fingerprint | Couverture golden/cross-validation réussie |
| Scénarios logiques | Copule générique refusée en présence de contraintes dures | Couverture cross-validation réussie |
| Reproductibilité | PCG64 explicite, seed/fingerprints conservés | Tests golden/cross-validation réussis |
| Harness PostgreSQL | Propriétaire de schéma non-superutilisateur | Code de fixture revu ; nécessite runtime PG16 |
| Packaging | Version 0.6.4, manifeste de package, schemas/docs embarqués | Construction wheel vérifiée séparément |

## Résultats de tests exécutés

Environnement local : Python 3.13.5, NumPy 2.3.5, SciPy 1.17.0, pytest 9.0.2.

| Commande / lot | Résultat |
|---|---:|
| `python -m compileall -q polyrisk tests` | PASS |
| `tests/architecture tests/smoke tests/golden/test_contracts.py` | 57 passed |
| `tests/golden/test_golden.py tests/golden/test_v06_modules.py` | 60 passed, 2 skipped |
| `tests/golden/test_crossvalidation.py -k 'not fit_rho'` | 47 passed |
| `tests/golden/test_crossvalidation.py -k 'fit_rho'` | 5 passed |
| `tests/integration` (sans PG16) | 86 skipped — PostgreSQL absent |
| Collecte intégration | 86 tests collectés |

Les deux tests sautés utilisent des propriétés Hypothesis. La dépendance n'était pas disponible dans cet environnement ; ces tests ne sont pas comptés comme réussis.

Les tests PostgreSQL n'ont pas été exécutés. La collecte seule trouve 86 tests. Le mode strict a été lancé sur un test et a échoué comme prévu à l'initialisation du fixture, car `initdb`, `pg_ctl` et `psql` sont absents. Aucun résultat de collecte ou de skip n'est présenté comme une validation SQL.

La wheel `polyrisk_core-0.6.4-py3-none-any.whl` a été construite, contrôlée (schémas SQL et migration présents), installée dans un répertoire isolé et importée ; une simulation contrainte a été exécutée à partir de cette installation.

## Correctifs d'accès SQL

1. La migration révoque les anciens privilèges directs de `polyrisk_forecast_api` sur `private.forecast`, les lots, assignations et ancrages, puis réattribue le minimum.
2. La soumission utilise `private.submit_forecast()` et ne renvoie pas le payload de prévision.
3. L'ancienne policy d'insertion directe API est supprimée.
4. Le scorer ne lit que les colonnes d'identité minimales du forecaster ; les identifiants de sujet et handles restent inaccessibles.
5. Le scorer ne voit les lignes de prévision/assignation qu'après révélation via RLS.
6. Le harnais PostgreSQL exécute les scripts applicatifs en tant que propriétaire non-superutilisateur.

## Vérifications encore bloquantes

- Exécuter `POLYRISK_REQUIRE_POSTGRES=1 ./scripts/validate.sh` sur PG16.
- Installer l'extra `[test]` dans un environnement connecté et exécuter les deux propriétés Hypothesis.
- Vérifier les scénarios de migration sur une copie de base v0.6 représentative, notamment les anciens grants et policies.
- Réaliser un audit d'authentification multi-tenant : le GUC sujet n'est pas une preuve d'identité non forgeable.
- Lancer les tests contractuels réels des futurs services API, ingestion, LLM et frontend quand ils existeront.

## Décision

Le noyau Python a une couverture locale utile et les changements Crowd sont préparés avec tests d'intégration. **Ne pas déclarer le schéma validé ni activer la bêta Crowd avant une exécution réelle sur PostgreSQL 16 et une résolution de l'identité multi-tenant.**
