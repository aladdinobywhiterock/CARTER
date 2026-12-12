# POLYRISK v0.6.1 — notes de durcissement

Cette version ne change pas les formules de production ni les DDL v0.6. Elle rend les tests et la livraison du noyau plus reproductibles et documente les anomalies découvertes en validation.

1. `pyproject.toml` déclare le package, NumPy/SciPy et l'extra `[test]` (pytest/Hypothesis).
2. `README.md` documente installation et limites de portée.
3. `scripts/validate.sh` sépare les tests Python et l'exigence PostgreSQL.
4. `POLYRISK_REQUIRE_POSTGRES=1` transforme une absence de PostgreSQL en échec CI, pas en skip silencieux.
5. Le harnais d'intégration fonctionne avec un utilisateur non-root, ou sous `nobody` si exécuté par root.
6. Les tests d'architecture AST contrôlent la pureté du noyau.
7. Le test Monte Carlo d'états extrêmes utilise un comptage par bits, évitant le tri de 1 000 000 de lignes.

Les correctifs SQL SEC-01, SEC-02 et DB-01 ne sont volontairement pas injectés dans le schéma cible sans possibilité d'exécution PostgreSQL 16. Ils figurent dans le rapport et le backlog, avec tests requis avant fusion.
