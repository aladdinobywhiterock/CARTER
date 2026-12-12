# POLYRISK — contrats inter-composants à figer avant développement applicatif

Le noyau v0.6 expose des fonctions Python mais l'archive ne contient pas encore d'API ni d'adaptateurs. Avant de développer en parallèle les services, figer ces contrats comme OpenAPI + schémas JSON/Pydantic versionnés.

## 1. Contrat commun de calcul

Tout calcul exposé à un utilisateur doit porter au minimum :

```json
{
  "report_id": "uuid",
  "as_of": "timestamp UTC",
  "status": "validated | unvalidated | unavailable | stale | repaired",
  "formula_version": "string",
  "input_snapshot_ids": ["id"],
  "input_hash": "sha256",
  "environment_id": "id",
  "warnings": [],
  "metrics": {}
}
```

Ne jamais remplacer `unavailable`, `unknown` ou une valeur manquante par zéro. Ne jamais omettre `status` lors de la sérialisation des résultats horizon/ES/corrélation.

## 2. Identifiants canoniques

- `platform_id` : identifiant stable de plateforme.
- `platform_event_id` / `platform_market_id` / `outcome_id` : références natives conservées, jamais recyclées.
- `canonical_market_id` : identifiant interne ; aucune fusion cross-platform sans relation de règles explicitement classée.
- `rules_version_id` et `effective_rules_hash` : obligatoire pour chaque décision de résolution ou chaque forecast.
- `snapshot_id` : identifie un snapshot immuable, avec `observed_at`, `source_ts`, `quality`, `content_hash` et référence de payload.
- `subject_id` : identifiant interne privé ; ne jamais publier adresse wallet en clair dans les logs/LLM.

## 3. Contrat qualité des snapshots

Statuts autorisés : `ok`, `stale`, `partial`, `one_sided`, `crossed`, `empty`, `unavailable`, `repaired` selon le type de donnée.

Le service aval doit refuser tout calcul dont les champs obligatoires sont absents, dont l'âge excède le TTL du type de donnée ou dont les timestamps ne sont pas comparables. L'API restitue le statut et les raisons de refus.

## 4. Contrat des résultats quantitatifs

- `ENB` : valeur, version de covariance, base/facteurs, stabilité temporelle et statut.
- `ESBounds` : `es_min`, `es_max`, statuts séparés (`computed`, `too_many_loss_levels`, `time_budget_exceeded`, `solver_error`, `non_additive_across_blocks`) et nombre de niveaux.
- `HorizonResult` : distribution/P&L, `max_abs_shift`, shifts par marché, observations, statut ; ne jamais utiliser une API qui retourne le P&L seul.
- `Correlation` : `rho_latent` et `phi_payoff` doivent être nommés séparément ; hypothèse de copule, période, nombre de blocs, IC et statut.
- `Liquidity` : carnet `as_of`, bid/ask, VWAP, profondeur, taille cible, slippage, frais, état du carnet.
- `PlatformExposure` : plateforme, contract_set, collateral_unit, timestamps homogènes, quality, haircuts hypothétiques distincts du cas central.

## 5. Contrat de l'ingestion

Un adaptateur retourne un objet brut signé par provenance, pas un modèle métier final :

- réponse brute ou payload chiffré selon classe de données ;
- hôte/endpoint connus par allowlist ;
- `request_hash`, `content_hash`, `api_version`, `source_ts`, `observed_at` ;
- statut de pagination/complétude ;
- aucune écriture réseau non GET ;
- retries idempotents, backoff, timeout et circuit breaker ;
- séparation physique des payloads publics et privés.

## 6. Contrat de l'IA

Le service IA ne reçoit que texte public de règles et contexte strictement nécessaire. Il ne reçoit ni adresse, ni position, ni bankroll, ni identité de prévisionniste.

La sortie comprend citations littérales, offsets sur texte normalisé, catégories, statut et version de modèle/prompt. Une citation introuvable, un champ supplémentaire ou un format non conforme entraîne le rejet, pas une réparation silencieuse.

## 7. Contrat de sécurité

- API publique : lecture seulement, quotas, limites de payload, pagination, erreurs normalisées.
- Auth wallet : SIWE pour prouver un message, nonce one-shot, domain/URI/chain/expiration validés ; aucune signature de transaction.
- Egress : deny-by-default ; domaines et verbes HTTP allowlistés.
- Secrets : KMS/secret manager ; jamais en variable de logs/trace ; rotation et révocation testées.
- LLM : aucun outil, aucun accès réseau, données non fiables encapsulées.
- DB : rôles par service, grants minimaux ; aucun service owner.

## 8. Idempotence et erreurs

- Toutes les tâches d'ingestion ont une clé idempotente `(platform, endpoint, request_hash, source_ts/observed_at)`.
- Les retries ne créent pas de doublons métiers ; les observations d'un même contenu à deux instants restent distinctes.
- Les jobs longs utilisent un identifiant de tâche et un état `queued/running/succeeded/failed/cancelled`.
- Les erreurs distinguent : validation, source/rate-limit, timeout, incohérence des données, solver unavailable, budget dépassé, permission et incident interne.

## 9. Versionnement

Toute évolution incompatible d'API/DTO donne une nouvelle version majeure ou un champ optionnel avec migration documentée. Toute formule, transformation, feature, modèle IA, prompt, règle effective et source de données possède une version ou un hash auditable.
