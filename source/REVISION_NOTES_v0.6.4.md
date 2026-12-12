# POLYRISK v0.6.4 — journal des corrections

## Motif de livraison

Cette version est une correction directe du paquet v0.6.3 après revue technique. Elle ferme des chemins d'accès Crowd trop larges, réduit l'exposition des identifiants de contributeurs, retire une policy d'insertion devenue inutile et renforce les tests de sécurité/migration. Elle complète aussi la validation du noyau quantitatif déjà introduite en v0.6.3.

## Correctifs appliqués

### SEC-01 — soumission Crowd sans DML direct

- `polyrisk_forecast_api` ne dispose d'aucun privilège direct `SELECT`, `INSERT`, `UPDATE` ou `DELETE` sur `private.forecast`.
- La soumission passe uniquement par `private.submit_forecast(...)`, fonction `SECURITY DEFINER` avec `search_path` fermé.
- La fonction valide le sujet courant, le statut ouvert du lot, puis laisse les triggers vérifier l'assignation, l'éligibilité des données de marché, les versions de règles, les clés de chiffrement et les autres invariants.
- La fonction retourne seulement `forecast_id`, `submitted_at` et `receipt_hash`.
- L'ancienne policy `forecast_api_insert_open` est supprimée et n'est plus recréée : il n'existe donc plus de policy d'insertion directe associée à un privilège absent.
- Les tests vérifient l'absence de DML direct et le comportement de la procédure.

### SEC-02 — minimisation des données visibles par le scorer

- Les anciens privilèges complets et les éventuels grants de colonnes sensibles sur `private.forecaster` sont révoqués explicitement.
- Le scorer ne reçoit que `SELECT (id, created_at, verified_at)`.
- Les colonnes `subject_id`, `handle_cipher`, `handle_hmac` et les identifiants de clés ne sont pas accessibles au rôle scorer.
- La migration 0062 révoque également d'anciens grants trop larges avant d'attribuer le droit de colonne minimum.

### SEC-03 — matrice et tests de privilèges

- Ajout de tests d'intégration pour la minimisation des colonnes du scorer.
- Ajout de tests pour le rejet d'une soumission sans assignation et après fermeture du lot.
- Test de migration enrichi pour simuler un ancien `SELECT` complet du scorer puis vérifier la révocation.
- Tests statiques vérifiant que la policy d'insertion API directe n'est plus créée.

### DB-01 — réalisme du propriétaire SQL de test

- Les schémas, rôles et données de seed sont installés avec `SET ROLE polyrisk_owner`.
- `polyrisk_owner` est `NOLOGIN NOSUPERUSER` ; le superutilisateur `tester` ne sert qu'au bootstrap du cluster, aux créations/suppressions de bases et au contrôle du test.
- Le test d'ownership vérifie les privilèges par défaut avec un propriétaire non-superutilisateur.

### Quantitatif / reproductibilité

La v0.6.4 conserve les correctifs du noyau introduits dans le paquet remédié :
- les bornes ES et la réconciliation exigent un espace d'états admissible et complet, identifié par fingerprint ;
- les scénarios avec contraintes logiques dures refusent la copule générique et demandent une loi explicite sur les états admissibles, avec vérification des marges ;
- RNG explicite `PCG64`, seed et fingerprints de paramètres ;
- `horizon_simulation` conserve diagnostics, statut et observations dans son résultat.

## Limites résiduelles connues

- Le contexte sujet basé sur `polyrisk.subject_id` reste un GUC défini par le service. Il protège contre les oublis de filtres et bugs d'accès ordinaires, mais pas contre la compromission totale d'un service partagé capable de changer ce GUC. Une identité DB/proxy non forgeable est requise avant une exploitation multi-tenant à menace élevée.
- PostgreSQL 16 n'est pas installé dans l'environnement de préparation. Les tests d'intégration SQL ont été collectés (85 tests) mais non exécutés en runtime. Le SQL n'est donc pas certifié en exécution par cette livraison.
- Hypothesis n'est pas installé et n'a pu être téléchargé ; deux tests property-based ont été signalés comme ignorés. Ils doivent s'exécuter dans la CI stricte.
- GitHub Actions n'a pas été exécuté dans le dépôt distant.
