# POLYRISK v0.6 — rapport de validation technique et d'architecture

**Version auditée :** archive `POLYRISK_v0.6.zip`  
**Date de validation :** 11 décembre 2026  
**Paquet de durcissement fourni :** v0.6.1 (outillage de validation, pas une release de production)  
**Périmètre :** revue des sources présentes dans l'archive, exécution des tests Python disponibles, analyse statique des frontières du noyau et inspection statique des scripts SQL.  
**Empreinte SHA-256 de l'archive source :** `1c0a17c793436cd1eafb3ce52151230ad811fc8f30098fb8e94c76b5323a577a`

---

## 1. Verdict exécutif

### Décision : NO-GO pour la production et pour une bêta Crowd ; GO conditionnel pour poursuivre le développement du noyau quantitatif.

La v0.6 contient un noyau quantitatif sérieux : tests de contrats, validation croisée avec SciPy, vérifications de bornes de risque, modèles de dépendance, logique de blocs, liquidité et scoring. La séparation du noyau de formules vis-à-vis du réseau, des bases de données et du LLM est cohérente et est maintenant protégée par des tests statiques dédiés dans le paquet v0.6.1.

En revanche, la livraison v0.6 n'est **pas l'application POLYRISK complète**. Elle ne contient pas les connecteurs, le pipeline d'ingestion, l'API, le frontend, l'orchestration LLM, le stockage objet, le déploiement, le monitoring ni la CI de production. Les scripts SQL n'ont pas pu être exécutés sur PostgreSQL 16 dans cet environnement.

Un défaut de sécurité bloque en particulier le lancement du Crowd : les privilèges SQL accordent un accès `SELECT` direct aux prévisions scellées à `polyrisk_forecast_api`, et au rôle de scoring sur les prévisions sans filtrage SQL du statut du lot. Cela contredit le principe de soumission aveugle.

**Conclusion :** le noyau numérique est encourageant et largement testé sur les tests déterministes exécutables ; la couche de données et de sécurité doit être corrigée et réellement testée ; l'architecture applicative reste à construire.

## 2. Portée réellement inspectée

L'archive contient notamment :

- `POLYRISK_SPEC_v0.6.md` et `REVISION_NOTES_v0.6.md` ;
- le package `polyrisk/formulas/` : noyau principal et sous-modules de contrôles, blocs, copule, liquidité, rendements, scoring et backtest ;
- `schema/schema_v0.5.sql`, `schema/schema_v0.6.sql` et `schema/roles_v0.6.sql` ;
- les tests `golden/` et `integration/`.

L'archive ne contient pas :

- adaptateurs Polymarket/Kalshi ni clients d'ingestion ;
- workers, files de tâches ou ordonnanceur ;
- application FastAPI, schémas OpenAPI, API d'audit ou API de prévision ;
- frontend Next.js ;
- service LLM, sanitation service, console de revue humaine ;
- implémentation du KMS/HSM, stockage objet immuable et gestion des clés ;
- Dockerfile/Compose, manifests de déploiement, Terraform/Helm ;
- workflows CI/CD, politique egress ou monitoring applicatif.

Il est donc impossible de valider un parcours utilisateur complet, un contrat inter-service, la sécurité réseau, la conformité d'un connecteur ou le comportement de bout en bout à partir de cette archive seule.

## 3. Méthode et environnement

Environnement observé :

| Élément | Valeur |
|---|---|
| Python | 3.13.5 |
| NumPy | 2.3.5 |
| SciPy | 1.17.0 |
| pytest | 9.0.2 |
| Hypothesis | absent |
| PostgreSQL 16 (`initdb`, `pg_ctl`, `psql`) | absent |
| Docker | absent |
| Parser PostgreSQL dédié (`pglast`/équivalent) | absent |

Contrôles effectués : compilation bytecode, import du package, installation éditable sans résolution de dépendances, tests de contrats, tests croisés par groupes, suite golden, tests statiques AST du noyau, inspection des rôles/RLS/triggers SQL et contrôle du comportement du harnais PostgreSQL en mode strict.

**Limite importante :** aucun serveur PostgreSQL n'étant disponible, le SQL n'est pas déclaré syntaxiquement exécuté, ni validé fonctionnellement. L'analyse SQL présentée ci-dessous est une revue statique des fichiers et des privilèges.

## 4. Résultats des tests effectivement exécutés

| Contrôle | Résultat | Interprétation |
|---|---:|---|
| `compileall` sur `polyrisk/` et `tests/` | PASS | Tous les fichiers Python compilent |
| Import de `polyrisk.formulas` et sous-modules | PASS | Import runtime du noyau |
| Installation éditable `pip install -e . --no-deps` | PASS | Métadonnées de package / build éditable |
| Tests statiques d'architecture ajoutés | 3 PASS | Aucun import réseau/I/O/DB/LLM identifié dans le noyau ; aucun appel AST de signing/envoi ; métadonnées déclarées |
| Suite `golden/` avec shim de collecte Hypothesis | 145 PASS, 2 SKIP | Les deux tests property-based ont été explicitement sautés, pas simulés ni exécutés |
| Ensemble `architecture/` + `golden/` avec shim | 148 PASS, 2 SKIP | 150 cas collectés au total |
| Tests croisés `test_crossvalidation.py` | 51 PASS | Exécutés en groupes pour isoler les coûts de calcul |
| Tests PostgreSQL | 75 SKIP | PostgreSQL 16 absent ; aucun de ces tests n'est compté comme réussi |
| Mode `POLYRISK_REQUIRE_POSTGRES=1` | ÉCHEC ATTENDU | Le harnais refuse maintenant de laisser passer une CI sans PostgreSQL |

### Précision sur Hypothesis

La machine ne disposait pas de la dépendance Hypothesis. Pour exécuter le reste de la suite, un shim local temporaire a marqué les deux tests `@given` comme ignorés. Ce shim **n'est pas inclus** dans le paquet v0.6.1. Pour la validation officielle, il faut installer `pip install -e '.[test]'` dans un environnement avec Hypothesis et exécuter la suite sans shim.

### Optimisation d'un test

Le test de stress extrême utilisait `np.unique(..., axis=0)` sur un million de tirages binaires. Cette opération trie toutes les lignes et était inutilement coûteuse. Le paquet v0.6.1 remplace ce calcul par un encodage binaire et `np.bincount`, sans modifier le modèle ni la tolérance statistique testée.

## 5. Résultats quantitatifs

Les tests déterministes et validations croisées exécutés couvrent notamment :

- CDF normale bivariée contre SciPy pour plusieurs corrélations, y compris proches de `-1` et `+1` ; limites exactes, bornes de Fréchet, symétrie et continuité au seuil numérique ;
- table de stress extrême comparée à une simulation Monte Carlo d'un million de tirages ;
- matrice de corrélation stressée et projection Higham ;
- bornes ES comparées à des programmes linéaires de référence et à une énumération de lois admissibles ;
- non-additivité de `ES_min`, additivité de `ES_max` dans les conditions définies ;
- réconciliation des marges, diagnostics de recentrage à horizon, estimation de corrélation et bootstrap par blocs ;
- exposition de plateforme/collatéral et indisponibilité en l'absence de données cohérentes ;
- validation des entrées invalides et contrats numériques.

Ces résultats valident des fonctions isolées dans les cas testés. Ils ne valident pas encore la chaîne complète « snapshots → normalisation → positions → scénarios → rapport API ».

## 6. Anomalies bloquantes et corrections requises

### SEC-01 — Prévisions scellées lisibles par le rôle API Crowd

**Sévérité : CRITIQUE — bloque la bêta Crowd.**

Preuve statique : `schema/roles_v0.6.sql`, lignes 77–83 :

- `polyrisk_forecast_api` reçoit `SELECT, INSERT` sur `private.forecast_batch`, `private.forecast_assignment`, `private.forecast` et `private.batch_anchor` ;
- `polyrisk_scorer` reçoit `SELECT` direct sur `private.forecast` et `private.forecast_assignment`.

Le modèle de données ne montre pas de RLS/politique de lecture conditionnée au statut `revealed`/`scored` pour ces tables. Le rôle API peut donc lire les valeurs de prévision et métadonnées des autres contributions avant révélation ; le rôle scorer n'est pas SQL-gardé par le statut du lot. Le contenu de thèse est chiffré, mais `p`, `p_market`, les identifiants, horodatages et autres métadonnées restent consultables.

**Correctif requis :**

1. Retirer le `SELECT` direct sur `private.forecast` au rôle `polyrisk_forecast_api`.
2. Retirer le `SELECT` direct global sur `private.forecast_assignment` et exposer uniquement les assignations propres à l'utilisateur via une fonction contrôlée.
3. Faire créer la prévision par une fonction `SECURITY DEFINER` soigneusement bornée, qui valide identité/assignation/lot et ne renvoie que le reçu et les champs autorisés.
4. Ne permettre au scorer de lire les prévisions qu'après transition DB du lot à `revealed` ou `scored`, avec contrôle effectif dans la base (RLS ou fonction d'accès dédiée), pas seulement dans le code applicatif.
5. Ajouter des tests négatifs explicites : lire une prévision avant révélation doit échouer ; après révélation, seul le rôle scorer autorisé peut accéder au périmètre du lot.

Ce correctif SQL n'a pas été appliqué dans ce paquet car il nécessite une validation PostgreSQL 16 réelle ; il doit être conçu puis livré sous forme de migration testée.

### SEC-02 — La RLS par GUC ne protège pas contre un service compromis

**Sévérité : ÉLEVÉE.**

`private.current_subject()` lit `current_setting('polyrisk.subject_id')`. Le commentaire d'en-tête de `roles_v0.6.sql` reconnaît explicitement que le service peut positionner lui-même ce GUC : il protège contre les oublis de filtre applicatifs, pas contre une compromission du service.

**Correctif requis :** décider si le modèle de menace accepte ce compromis. Si l'isolation doit tenir face à un service compromis, utiliser des identités DB distinctes par tenant, un proxy de connexion de confiance ou des fonctions d'accès contrôlées avec preuve d'identité non forgeable par le rôle applicatif partagé. Ne jamais présenter le GUC partagé comme une frontière anti-compromission.

### SEC-03 — Pas de privilèges par défaut verrouillés pour les futurs objets

**Sévérité : ÉLEVÉE.**

Aucun `ALTER DEFAULT PRIVILEGES` n'a été trouvé dans les scripts de rôles. Le `REVOKE ... ON ALL FUNCTIONS` couvre les fonctions déjà créées, pas nécessairement les nouvelles fonctions ajoutées après l'installation.

**Correctif requis :** ajouter des `ALTER DEFAULT PRIVILEGES FOR ROLE <owner>` pour les schémas `market` et `private`, révoquer les droits par défaut à `PUBLIC`, et vérifier chaque futur objet. Tester explicitement l'ajout d'une nouvelle table et d'une nouvelle fonction après installation.

### SEC-04 — Bootstrap des rôles exige `CREATEROLE`

**Sévérité : MOYENNE / OPÉRATIONNELLE.**

`roles_v0.6.sql` crée les rôles (`CREATE ROLE` dans le bloc DO). Le test `test_non_superuser_owner.py` crée le propriétaire avec `NOSUPERUSER CREATEROLE`. Le commentaire de déploiement doit donc préciser ce privilège transitoire ou distinguer un bootstrap DBA qui précrée les rôles d'une phase d'application des grants par le propriétaire.

### DB-01 — Une assignation peut être simultanément répondue et marquée non-répondue

**Sévérité : MOYENNE.**

`private.forecast_assignment` contraint `responded` à correspondre à `responded_at`, mais ne contraint pas `nonresponse_code` à être NULL lorsque `responded=true`. Le trigger `private.mark_forecast_assignment_responded()` passe `responded=true` et remplit `responded_at`, mais ne nettoie pas `nonresponse_code`. Une assignation marquée `declined` puis soumise avant la clôture peut donc garder les deux états contradictoires.

**Correctif requis :** ajouter une contrainte `CHECK` mutuellement exclusive et/ou effacer `nonresponse_code` lors du passage à répondu. Ajouter un test d'intégration dédié.

### DB-02 — Course concurrente possible dans la validation `exactly_one`

**Sévérité : À INVESTIGUER AVANT CONFIRMATION EN PRODUCTION.**

La validation compare les membres de la contrainte au nombre de marchés catalogués pour l'événement/plateforme. La fonction de validation ne montre pas de verrou explicite sur le périmètre événement/plateforme. Deux transactions concurrentes (confirmation humaine et ajout d'un nouveau marché) doivent être testées avec un véritable test de concurrence sous `READ COMMITTED`, puis résolues par verrou/advisory lock ou niveau d'isolation explicite si une anomalie est reproductible.

Ce point est une hypothèse de risque de concurrence, pas un défaut reproduit dans ce runtime.

### QNT-01 — Une table d'états incomplète peut produire des bornes ES faussement étroites

**Sévérité : ÉLEVÉE — bloque l'exposition externe des métriques ES tant que le contrat d'entrée n'est pas renforcé.**

`_validate_states()` vérifie que les états sont binaires, non vides et sans doublons, mais ne vérifie pas qu'ils constituent l'ensemble complet des états admissibles. `es_bounds()` accepte directement ce tableau.

**Contre-exemple exécuté :** pour deux marchés avec marges `p=(0,5 ; 0,5)` et perte `L=(0,1,1,0)` sur les quatre états `(00,01,10,11)`, le moteur calcule `[ES_min, ES_max]=[0,1]`. Si on ne lui passe que le sous-ensemble `(00,11)` et les pertes correspondantes `(0,0)`, il retourne `[0,0]` avec statut `computed`. Il n'émet aucune erreur alors que le jeu d'états fourni est incomplet.

**Correctif requis :** ne pas accepter de matrice d'états arbitraire depuis l'API. Construire les états dans un objet canonique `AdmissibleStateSpace` contenant contraintes, empreinte et preuve de génération ; ou générer les états à l'intérieur de l'entrée métier. Pour petits `n`, vérifier l'égalité avec l'énumération attendue. Pour grands `n`, fournir une représentation de contraintes vérifiée plutôt qu'une simple matrice fournie.

### QNT-02 — Le wrapper `horizon_pnl()` masque le statut de validation

**Sévérité : MOYENNE.**

`horizon_simulation()` retourne un `HorizonResult` avec `status`, `max_abs_shift`, les shifts et le nombre d'observations. `horizon_pnl()` est exporté dans `__all__` et renvoie seulement `.pnl`, ce qui élimine le statut `unvalidated` et les diagnostics.

**Correctif requis :** interdire son utilisation dans le chemin de publication/API, le déprécier ou le faire retourner `HorizonResult`. Le rapport de risque doit conserver le statut et les shifts.

### QNT-03 — Le simulateur copule générique ne connaît pas les contraintes logiques

**Sévérité : ÉLEVÉE SI UTILISÉ COMME MOTEUR DE SCÉNARIOS COMPLET.**

`polyrisk/formulas/copula.py::simulate_outcomes()` reçoit des marges et une matrice de corrélation, puis simule les seuils binaires. Il n'accepte ni groupes `exactly_one`/`at_most_one`, ni relations `implies`/`excludes`, ni contraintes NegRisk. Les fonctions `logical_blocks()` et `admissible_states()` existent séparément, mais aucun orchestrateur d'application n'est livré pour garantir que le sampler générique ne soit jamais utilisé hors de son domaine.

**Démonstration exécutée :** avec deux marges à 0,5, une matrice identité et 200 000 tirages, le simulateur générique produit environ 25,1 % d'états `00` et 25,0 % d'états `11`. Si ces marchés appartiennent à un groupe `exactly_one`, environ 50,1 % des scénarios simulés violent la contrainte.

**Correctif requis :** séparer explicitement deux chemins : (1) copule sur marchés binaires sans contraintes dures compatibles ; (2) modèle catégoriel/états admissibles pour `exactly_one`, `at_most_one`, implication, exclusion et NegRisk. L'orchestrateur M4 doit valider les contraintes avant simulation et refuser le calcul si le modèle sélectionné n'est pas compatible. Ajouter un test où aucune simulation ne produit d'état interdit.

### ARCH-01 — L'archive ne contient pas les couches d'application

**Sévérité : BLOQUANT POUR LA VALIDATION END-TO-END.**

Le moteur de formules et le schéma sont présents, mais pas les connecteurs, l'API, le front, les workers, le service IA ou les déploiements. Les interactions inter-composants ne peuvent pas être testées. La prochaine étape doit être la création de contrats techniques versionnés (OpenAPI, DTO, événements, modèles d'erreur, timeouts, retries, idempotency keys) avant l'implémentation parallèle.

### ARCH-02 — Le noyau a une façade et plusieurs sous-modules, mais le module racine est volumineux

**Sévérité : MOYENNE / MAINTENABILITÉ.**

`polyrisk/formulas/__init__.py` contient environ 1 011 lignes, puis réexporte les sous-modules en fin de fichier. Ce n'est pas une erreur mathématique en soi, mais le point d'entrée est aussi un lieu d'implémentation. À terme, faire des sous-modules la source unique des fonctions et conserver `__init__.py` comme façade de réexport uniquement. Toute refactorisation doit rester couverte par les tests golden.

### DATA-01 — Les URI de stockage objet restent une responsabilité du service d'ingestion

**Sévérité : MOYENNE / SÉCURITÉ OPÉRATIONNELLE.**

Les tables `market.source_content` et `private.personal_source_snapshot` conservent `payload_uri` sous forme de texte. Le schéma ne prouve pas, à lui seul, que l'objet est dans le bucket attendu, immuable, chiffré avec la bonne clé et dont le hash de contenu est vérifié lors de chaque lecture/rejeu.

**Correctif requis :** URI générée côté serveur sous un préfixe/bucket allowlisté, aucun fetch d'URI arbitraire fourni par l'utilisateur, hash vérifié au dépôt et au rejeu, versioning/Object Lock côté stockage, clés personnelles gérées par KMS/HSM, politique de purge démontrée.

## 7. Durcissements livrés dans le paquet v0.6.1

Ces changements sont limités à l'outillage et aux tests ; les fonctions quantitatives de production et le DDL SQL v0.6 ne sont pas modifiés.

- `pyproject.toml` : métadonnées du package, dépendances runtime NumPy/SciPy et extra `test` avec pytest/Hypothesis ; extra `dev`.
- `README.md` : installation, tests, limites de portée et commandes.
- `scripts/validate.sh` : pipeline local standard ; mode strict PostgreSQL via `POLYRISK_REQUIRE_POSTGRES=1`.
- `tests/architecture/` : tests AST interdisant les imports I/O/réseau/DB/LLM et les appels de signing/envoi dans le noyau quantitatif.
- `tests/integration/conftest.py` : prise en charge d'un utilisateur non-root et mode strict qui échoue si PostgreSQL manque.
- `test_crossvalidation.py` : comptage des états Monte Carlo optimisé par codage binaire + `bincount`.

Le paquet ne comprend pas de correctif SQL de sécurité présenté comme validé. Les anomalies SEC-01 et QNT-01 doivent être corrigées dans une migration et une API testées avant le lancement.

## 8. Architecture cible et séquencement de remédiation

### Lot 0 — Bloquants de validation (avant toute nouvelle intégration)

1. Installer un environnement CI Python propre avec `pip install -e '.[test]'` ; lancer les tests Hypothesis réels.
2. Créer un job PostgreSQL 16 obligatoire ; exécuter les 75 tests d'intégration sans skip.
3. Corriger SEC-01 : aucune lecture de prévisions scellées par l'API ni par le scorer avant révélation.
4. Corriger QNT-01 : rendre impossible l'utilisation d'un ensemble d'états incomplet dans les calculs publics ES.
5. Corriger DB-01 et ajouter le test correspondant.
6. Ajouter les privilèges par défaut et le plan de bootstrap CREATEROLE.

### Lot 1 — Architecture applicative, contrat avant code

Créer et versionner :

- schémas Pydantic/DTO canoniques ;
- OpenAPI pour lecture wallet, marché, liquidité, scénario, forecast, consensus et audit ;
- contrats d'événements et de tâches asynchrones ;
- règles d'idempotence, retries, timeouts, quotas, erreurs, pagination et versionnement ;
- matrice de classification des données et diagramme de flux de données (PII, secrets, données de marché, prévisions chiffrées) ;
- threat model STRIDE et architecture egress deny-by-default.

### Lot 2 — Ingestion et stockage

- adaptateur GET-only par plateforme ;
- allowlist d'hôtes, TLS, timeout, quotas, retry/backoff et circuit breaker ;
- raw store non personnel versionné/immuable ; stockage personnel séparé et chiffré ;
- validation des schémas et qualité des snapshots ;
- réconciliation API ↔ chaîne avec bloc/hash et état de finalité ;
- replay idempotent depuis les payloads ;
- tests de rate limit, données manquantes, doublons, snapshots périmés et panne de fournisseur.

### Lot 3 — Services cœur

- normalisation et résolution des wallets/proxies ;
- positions nettes, combos et frais ;
- exposition par plateforme, contrat et collatéral ;
- liquidité de sortie ;
- clustering déterministe et contraintes logiques ;
- scénarios exacts sur états admissibles ; copule seulement dans son domaine d'application déclaré ;
- registre de calcul, snapshots, version de formule, graine et environnement.

### Lot 4 — API et interface

- API lecture seule, auth SIWE message-only quand nécessaire ;
- aucune transaction/clé/signing dans les contrats ou dépendances ;
- dashboards concentration, liquidité, risques communs, résolution et provenance ;
- UX claire `validated`, `unvalidated`, `unavailable`, `stale`, `repaired` ;
- aucune valeur absente présentée comme zéro ;
- accessibilité, internationalisation, pagination et export.

### Lot 5 — IA résolution

- sanitation de texte avec offset map ;
- parser LLM sans outils ni réseau ;
- schéma de sortie fermé et versionné ;
- citations exactes vérifiées côté serveur ;
- revue humaine ; file de correction et historique ;
- jeu de test annoté, mesure du rappel, calibration et dérive ;
- prompt/model registry et cache invalidé par texte, prompt et modèle.

### Lot 6 — Crowd

À commencer seulement après SEC-01 : assignations complètes, non-réponses observées, soumission aveugle, reçu hashé, batch anchor, révélation atomique, scoring après résolution, anti-Sybil/collusion, anonymisation et audit. Tests de fuite par rôle DB et scénario d'attaquant obligatoires.

### Lot 7 — Production

- IaC, environnements dev/staging/prod, secret manager/KMS ;
- sauvegarde chiffrée et exercice de restauration ;
- monitoring métriques/traces/logs sans PII ; alertes d'intégrité et de fraîcheur ;
- SLO, budget d'erreur, capacité et tests de charge ;
- runbooks incident, rotation clés, révocation connecteur, rollback DB/app ;
- pentest, revue dépendances/SBOM, scan secrets, tests egress et audit de permissions.

## 9. Critères d'acceptation obligatoires

### Python / quantitatif

- Tous les tests unitaires, contrats et property-based passent dans l'environnement verrouillé ; aucun shim.
- Couverture des frontières sur `p=0/1`, `rho=±1`, matrices PSD dégénérées, marges incompatibles, états incomplets, règlement fractionnaire, frais nuls/élevés, carnets unilatéraux/croisés/périmés.
- Reproductibilité avec environnement, version formule, inputs normalisés, snapshot et seed enregistrés.
- Toute fonction qui renvoie un statut d'incertitude doit conserver ce statut jusqu'au rapport utilisateur.
- Les fonctions ES ne peuvent consommer que des états canoniques complets et prouvés.
- Le sampler copule ne peut pas produire d'état qui viole une contrainte logique dure ; un groupe exclusif utilise un modèle catégoriel/états admissibles.

### PostgreSQL / sécurité

- 75 tests SQL passent sous PostgreSQL 16 ; zéro skip dans le job obligatoire.
- Test de non-superuser owner avec droits/bootstrap explicitement documentés.
- Le rôle API ne peut jamais lire une prévision scellée ou l'assignation d'un autre utilisateur.
- Le scorer ne lit aucun lot avant état `revealed`.
- Les services ne peuvent pas changer leur propre identité de sujet sans contrôle de confiance accepté dans le threat model.
- Pas de nouveaux droits publics sur fonctions/tables ajoutées après installation.
- Tests concurrence `exactly_one`, transitions de lot et ancrage Merkle.
- Effacement, destruction de clé et purge vérifiés sur les objets DB et le stockage objet.

### Application / production

- Contrats API versionnés et tests contractuels client/serveur.
- Egress deny-by-default et seules méthodes/hôtes autorisés.
- Aucune dépendance ou route d'écriture blockchain.
- Tests de charge avec objectifs p95 mesurés et datasets réalistes.
- Restaurer une sauvegarde et rejouer des snapshots de bout en bout.
- Pas de lancement public sans portes juridiques G0/G1/G2 et revue indépendante G3.

## 10. Gating final

| Porte | Conditions minimales | Décision actuelle |
|---|---|---|
| G0 — données / périmètre légal | droits d'accès, stockage, dérivés, redistribution et pays cible validés | NON VALIDÉE ici |
| G1 — données personnelles / bêta | base légale, minimisation, rétention, effacement, DPA, sécurité | NON VALIDÉE ici |
| G2 — offre publique / commerciale | qualification juridique produit/juridiction, CGU, données et modèle économique | NON VALIDÉE ici |
| G3 — sécurité technique production | pentest, PostgreSQL, CI, secrets, egress, restauration, SLO | NON VALIDÉE |

## 11. Commandes de validation à exécuter dans le dépôt développeur

```bash
python -m pip install --upgrade pip
python -m pip install -e '.[test,dev]'
python -m compileall -q polyrisk tests
python -m pytest -o addopts= -q tests/architecture tests/golden
POLYRISK_REQUIRE_POSTGRES=1 python -m pytest -o addopts= -q tests/integration
```

Les quatre commandes doivent être exécutées dans une image CI propre et enregistrées comme artefact de build. Une CI verte ne doit pas accepter de tests SQL ignorés ni de property tests non collectés.

---

## 12. Conclusion finale

La v0.6 présente un socle quantitatif sérieux, mais la validation actuelle n'autorise pas de dire que l'architecture POLYRISK complète est validée. La base SQL n'a pas été exécutée, le contrôle d'accès au Crowd présente une faiblesse bloquante et les couches applicatives absentes empêchent la validation end-to-end.

**Statut global :**

- noyau quantitatif : **PASS CONDITIONNEL** sur les tests déterministes exécutés ;
- packaging/tests : **PASS APRÈS DURCISSEMENT v0.6.1**, sous réserve d'exécuter Hypothesis réel ;
- schéma PostgreSQL : **NON VALIDÉ RUNTIME** ;
- sécurité Crowd/RLS : **NO-GO** avant SEC-01 ;
- intégration plateformes / API / UI / IA : **NON LIVRÉE DANS L'ARCHIVE** ;
- production : **NO-GO**.

La prochaine décision correcte n'est pas d'ajouter une nouvelle fonctionnalité. C'est de corriger les contrôles d'accès, d'exécuter PostgreSQL 16 en CI et de fermer les contrats d'architecture inter-composants.

---

## 13. Addendum du 12/12/2026 — ce qui a été exécuté depuis

Ce rapport a été rédigé sur l'archive v0.6 avant que PostgreSQL 16 ne soit disponible. Trois de ses constats ne sont plus d'actualité ; les autres tiennent.

**Résolu par exécution :**

- **Le schéma SQL a été exécuté.** DDL appliqué sur cluster neuf, migrations 0062 et 0063 comprises, puis 101 tests d'intégration sous `POLYRISK_REQUIRE_POSTGRES=1` : 0 échec, 0 skip, sur Windows et sous Ubuntu 24.04. Le statut « NON VALIDÉ RUNTIME » est donc levé pour les privilèges, la RLS, les triggers, la concurrence multi-session, la sauvegarde/restauration et la purge d'un sujet.
- **Hypothesis a été exécuté réellement** (6.170.9 / 6.173.2), sans shim : 2 propriétés, 0 skip.
- **La faiblesse d'accès Crowd (SEC-01) est fermée par preuve** : `test_forecast_api_cannot_read_or_reveal_its_own_submissions` et `test_scorer_can_read_forecasts_only_after_batch_reveal` vérifient le refus avant révélation et l'accès restreint après.

**Toujours valide :**

- Les couches applicatives (API, UI, adapters, LLM) ne sont pas dans l'archive : la validation end-to-end reste impossible et `ARCH-01` reste ouverte.
- `polyrisk.subject_id` reste un GUC modifiable par tout rôle capable d'exécuter du SQL : l'isolation dépend de l'identité de connexion, non d'une barrière DB. `SEC-02` reste partielle.
- Le rapport recommandait d'exécuter les quatre commandes « dans une image CI propre et enregistrées comme artefact de build ». C'est fait dans un conteneur Ubuntu 24.04 avec rapports JUnit conservés, et le workflow GitHub Actions a tourné à distance le 15/12/2026 : cinq runs verts sur `main` (49540780073, 49542181178, 49542971039, 49549373312, 49550530039), 2 jambes Python 3.12/3.13 × 278/0/0/0.
- Production : **NO-GO** maintenu, pour les portes G0/G1/G2 et non plus pour défaut d'exécution SQL.
