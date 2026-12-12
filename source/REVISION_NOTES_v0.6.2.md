# POLYRISK v0.6.2 — remédiations exécutées

## Correctifs Python

1. **QNT-01 fermé côté noyau :** `es_bounds` et `reconcile_marginals` refusent les tableaux d'états partiels/non attestés. Les espaces contraints sont construits par `admissible_state_space(n, constraints)`, vérifiés par reconstruction et fingerprint SHA-256. Le chemin portefeuille crée cet objet en interne.
2. **QNT-03 fail-closed :** ajout de `simulate_portfolio_outcomes`. Sans contrainte dure, il peut utiliser la copule générique. Avec contrainte, il refuse la copule et exige une distribution catégorielle dont les probabilités sont non négatives, somment à 1 et reproduisent les marges déclarées. Les échantillons proviennent exclusivement des états admissibles.
3. Les résultats de simulation exposent le type de modèle et le fingerprint de l'espace d'états.

## Correctifs SQL préparés

1. **SEC-01 :** séparation des rôles de soumission, opérateur de lot et scoring ; aucun SELECT du contenu des prévisions pour l'API ; RLS du scorer après révélation uniquement.
2. **DB-01 :** contrainte responded/nonresponse_code et nettoyage du code au moment où le trigger enregistre une soumission.
3. Fonctions SECURITY DEFINER à `search_path` figé pour que les triggers fonctionnent sans redonner de SELECT direct aux services.
4. Migration `schema/migrations/0062_crowd_access_and_assignment_integrity.sql`.

## Tests disponibles

- Tests unitaires déterministes de non-régression QNT-01/QNT-03 dans `tests/smoke/test_architecture_remediations.py`.
- Tests golden adaptés au contrat d'espace d'états vérifié.
- Tests PostgreSQL ajoutés pour refuser la lecture des prévisions scellées et vérifier la visibilité après révélation.
- Test DB-01 ajouté pour la transition non-réponse → réponse.

## Limites

Le SQL n'a pas été exécuté faute de PostgreSQL 16 dans l'environnement. Les tests Hypothesis nécessitent installation de l'extra `[test]`; le shim local ne lance pas les propriétés. La correction QNT-03 fournit un mécanisme sûr, pas une calibration empirique de la loi catégorielle.
