# POLYRISK — Spécification technique & Roadmap

**Analyse du risque de portefeuilles sur marchés prédictifs — lecture seule, sans exécution**

| | |
|---|---|
| Version | 0.6 — 10 décembre 2026 |
| Statut | **Bloquée avant ingestion de plateforme** : G0/G1/G2 et validation de la migration restent obligatoires (§0.1, §7, §11) |
| Principe fondateur | *Moteur d'analyse du risque : aucune garde de fonds, aucune clé, aucun ordre.* |
| Cible | À confirmer par la porte G0 (§0.1) |
| Fichiers associés | `polyrisk/formulas/` (package pur), `tests/golden/` (147 tests), `tests/integration/` (75 tests PostgreSQL 16), `schema/schema_v0.6.sql`, `schema/roles_v0.6.sql` |
| Changements | Annexe A (v0.3), Annexe B (v0.4 → v0.5), **Annexe C (audit v0.5 → v0.6 : 15 défauts corrigés (5 module, 10 SQL), ce qui reste non validé)** |

---

## 0. Résumé exécutif

POLYRISK rend visibles trois risques mal mesurés :

1. **Concentration cachée** — plusieurs positions dépendent du même événement.
2. **Risque de résolution** — le contrat est réglé selon ses règles et ses sources, qui peuvent être ambiguës, précisées après coup ou contestées.
3. **Risque de liquidité et d'immobilisation** — la valeur affichée au mid n'est pas la valeur récupérable, ni la date à laquelle elle le sera.

**Hiérarchie des mesures, de la plus sûre à la plus fragile.** Le produit les présente dans cet ordre et ne les fusionne jamais en un score unique.

| Niveau | Ce qui est calculé | Hypothèse statistique | Disponible en |
|---|---|---|---|
| 1. Exact | Paiement du portefeuille dans chaque issue d'un bloc logique, perte maximale | Aucune (suppose un règlement conforme aux contraintes) | P1 |
| 2. Encadré | Intervalle d'ES sur toutes les dépendances compatibles avec les prix | Marges seulement | P1 |
| 3. Horizon | VaR/ES mark-to-market à 1 et 7 jours par simulation historique | L'historique récent est informatif | P2 |
| 4. Scénarisé | Scénarios déclarés, copules, stress | Explicite, étiquetée `scenario_only` | P2 |
| 5. Estimé | Dépendance des issues, consensus crowd, sizing | Forte, non démontrable à court terme | Piste de recherche |

La v0.3 plaçait le niveau 5 sur le chemin critique. Les calculs de puissance (§5.6, §5.8) montrent qu'il n'est pas atteignable dans les délais annoncés.

**Limites à afficher dans le produit :**

- Le prix de marché est un **benchmark observable**, pas une probabilité vraie.
- La co-mouvance des prix, la dépendance des issues et les relations logiques sont trois objets différents.
- Une donnée insuffisante produit `unavailable` ou `unvalidated`, **jamais un feu vert implicite**.
- Aucune sortie n'est un ordre, une recommandation personnalisée ou une garantie.

### 0.1 Trois décisions bloquantes (à prendre avant de coder l'ingestion)

Constats issus des textes consultés les 8 et 9 décembre 2026. **Ce sont des lectures non juridiques, à faire confirmer par un conseil.**

**1. Droits sur les données Polymarket.** Les conditions d'utilisation en vigueur depuis le 11 août 2026 [S1] interdisent, sauf accord écrit, aux « Capital Market Clients » (hedge funds, market makers, sociétés de trading pour compte propre, gérants, fintechs, etc.) et aux distributeurs de données d'accéder aux données ou de les utiliser, et interdisent de les exploiter commercialement auprès d'eux. La définition des données couvre l'API et la chaîne, y compris sous forme dérivée ou agrégée. **Deux des trois cibles de la v0.3 (market makers, fonds event-driven) relèvent de cette catégorie.** Une clause voisine interdit de vendre ou redistribuer les données à ces clients ou à des distributeurs de données sans accord écrit : un produit d'analyse dérivé des données pourrait être regardé comme tel. ICE a annoncé qu'il distribuerait les données de Polymarket aux institutionnels [S2].

**2. Droits sur les données Kalshi.** Les conditions de données [S3] limitent l'usage à un cadre personnel non commercial, excluent les œuvres dérivées et tout usage par une IA ; l'accord développeur [S4] réserve l'API au trading du membre et interdit de stocker, agréger ou partager sans autorisation écrite. **Kalshi sort du périmètre tant qu'aucune licence écrite n'est obtenue**, y compris pour M3.

**3. Cadre européen et français.** L'ESMA (3 juillet 2026) [S5] rappelle que les event contracts qualifiés d'instruments financiers relèvent des mesures nationales sur les options binaires : commercialisation, distribution et vente aux clients de détail interdites. L'ANJ considère ces plateformes illégales en France [S6] et a ordonné le blocage de Polymarket le 16 juillet 2026 pour promotion d'une offre illégale [S7]. Un service d'analyse destiné à des résidents français doit faire qualifier le risque d'être regardé comme une promotion.

**Options pour la porte G0 :**

| Option | Contenu | Ce qui la bloque |
|---|---|---|
| A. Licence | Demander à Polymarket (ou à son distributeur) un accord écrit pour un service d'analyse | Délai, coût et réponse inconnus |
| B. Moteur seul (*données apportées par le client*) | POLYRISK calcule sur des positions et des prix que le client fournit et pour lesquels il détient les droits ; aucune ingestion ni redistribution | Moins de valeur « clé en main » ; à valider juridiquement |
| C. Outil personnel | Usage propre, non commercial | Pas de produit |

**Proposition :** lancer la demande A immédiatement et construire le noyau des niveaux 1 et 2 selon B, qui ne dépend d'aucune plateforme.

---

## 1. Périmètre

### 1.1 In scope

- Positions Polymarket (plateforme internationale), **positions combinées (combos) incluses**, sous réserve de G0
- Portefeuilles saisis ou importés par l'utilisateur (hypothétiques ou réels)
- Tables de paiement exactes, encadrement du risque, risque à horizon, scénarios
- Liquidité de sortie, valeur de liquidation, immobilisation du capital
- Signalement des ambiguïtés de règles
- Recherche, hors chemin critique : dépendance estimée, crowd, calculateur de taille

**Hors périmètre initial :** Kalshi (licence), Polymarket US (plateforme distincte, à instruire séparément).

### 1.2 Non-goals — contraintes dures

| Interdit / limite | Enforcement attendu |
|---|---|
| Garde de fonds ou de clés privées | Aucun secret blockchain, wallet de service ou module de custody |
| **Détenir une clé d'API d'un compte de trading** | Aucun champ de saisie de clé de plateforme. Chez Kalshi, une clé créée sans préciser de portée a les droits de lecture **et d'écriture** [S8] ; import de fichier uniquement |
| Signer ou diffuser une transaction | Aucun code de transaction ; tests d'architecture, liste blanche de dépendances, filtrage réseau |
| Signer à la place de l'utilisateur | SIWE signé dans son wallet ; le serveur ne fait que vérifier |
| Router un ordre | Aucun connecteur d'écriture ; egress deny-by-default (§2.4) |
| Suivi de tiers | Ni alertes, ni historique persistant, ni classement sur un wallet non contrôlé |
| Profilage de wallets publics | Pas de collecte massive ; une adresse publique peut être une donnée personnelle |
| Conseil personnalisé | M6 désactivé tant que la qualification juridique n'est pas obtenue |
| Conflit d'intérêts | Pas d'affiliation ni de rémunération par les plateformes analysées |

**Contrôle de sécurité :** l'analyse AST et les scans de secrets sont des garde-fous, pas des preuves. Le contrôle décisif est appliqué à l'exécution (egress) et complété par une revue indépendante.

### 1.3 Principes de conception

1. **Fonctions pures d'abord** : le noyau chiffré n'a ni I/O, ni réseau, ni LLM.
2. **Exact avant estimé** : ne jamais estimer ce qu'une règle du contrat détermine.
3. **Encadrer avant de deviner** : si la dépendance est inconnue, publier un intervalle.
4. **Séparer les niveaux de preuve** (§0).
5. **IA bornée** : le LLM n'accède à aucune donnée de wallet et ne produit aucune décision quantitative.
6. **Reproductibilité documentée.**
7. **Fail closed** : données périmées ou incohérentes → pas de mesure.
8. **Continuité** : une petite variation des entrées ne doit pas produire un saut de la mesure ; tout calcul publié a un test qui le vérifie.

---

## 2. Architecture

### 2.1 Vue d'ensemble

```mermaid
flowchart TB
    subgraph SRC["Sources (lecture seule, sous réserve de G0)"]
        A1[Gamma API - marchés]
        A2[CLOB API - carnets]
        A3[Data API v2 - positions, combos, résolutions]
        A4[Chain Polygon - lecture RPC]
        A7[Import utilisateur]
    end

    ING[Ingestion + raw store marché immuable + versions de règles]

    subgraph STORE["Données"]
        C1[(Postgres : marché)]
        C4[(Postgres : personnel, effaçable)]
        C3[Registre d'audit]
    end

    subgraph CORE["Noyau - fonctions pures"]
        K1[Blocs logiques et tables de paiement]
        K2[Encadrement ES]
        K3[Horizon et scénarios]
        K4[Liquidité et immobilisation]
    end

    subgraph AI["IA bornée - sans données wallet"]
        E1[Parser de règles]
        E3[Revue humaine]
    end

    RES[Recherche isolée : dépendance, crowd, sizing]

    SRC --> ING --> C1
    A7 --> C4
    A3 --> C4
    C1 --> CORE
    C4 --> CORE
    C1 --> E1 --> E3 --> C1
    C1 --> RES
    CORE --> API[API] --> FRONT[Front]
    C3 -.audite.-> CORE
```

### 2.2 Stack

| Couche | Choix | Remarque |
|---|---|---|
| Ingestion | Python 3.12, `httpx` async, `tenacity` | Adaptateur par plateforme et par version d'API |
| Raw store | Parquet (stockage objet) | **Données de marché uniquement** |
| Base | Postgres 16 (`schema_v0.6.sql`, schéma cible) | Ajouter TimescaleDB quand le volume de prix le justifie |
| Numérique | NumPy, SciPy (dont HiGHS pour les programmes linéaires) | |
| Tests | `pytest`, `hypothesis` | |
| Tâches | Cron au départ ; Redis + RQ si nécessaire | Éviter l'infrastructure sans besoin mesuré |
| LLM | API, sortie JSON Schema, sans outils | Cache obligatoire |
| API / Front | FastAPI, Pydantic v2 / Next.js | |
| Auth | SIWE (EIP-4361) | Voir §6.1 pour les wallets Polymarket |
| Chaîne d'approvisionnement | Lockfile, `pip-audit`, liste blanche, `gitleaks` | |

**Faits plateforme à intégrer (consultés les 8 et 9 décembre 2026 ; à revérifier avant codage) :**

| Fait | Conséquence |
|---|---|
| CLOB V2 en service depuis le 28 avril 2026 ; collatéral pUSD à la place d'USDC.e [S9] | Adresses de contrats et unité de compte versionnées |
| Data API v2 depuis le 4 septembre 2026, v1 gelée, pagination par curseurs [S10] | Coder sur v2 |
| Combos : endpoint de positions distinct, paiement fractionnaire possible [S11] | Les lire, sinon la concentration est sous-estimée |
| Frais taker `C × taux × p × (1 − p)`, taux fixé par catégorie et consultable dans les détails de chaque marché [S12] | Lire le taux du marché, ne rien coder en dur |
| Wallets déployés depuis le 4 mai 2026 : *Deposit Wallet* par défaut ; Proxy et Safe plus anciens [S13] | L'adresse qui détient les tokens n'est pas celle du signataire |
| Règlement UMA : un litige prend environ 4 à 6 jours ; issue 50-50 possible (0,50 par token) ; précisions « Additional context » ajoutées après ouverture [S14] | Paiement dans [0, 1], versions de règles |

### 2.3 Principe d'auditabilité et reproductibilité

Chaque score publié stocke au minimum :

```text
score_id, input_hash, data_snapshot_id, raw_source_hashes,
code_commit, container_digest, dependency_lock_hash,
python_version, numpy_scipy_versions, blas_lapack_info,
rng_algorithm, rng_seed, draw_count,
formula_version, model_version, llm_provider, llm_model_revision,
prompt_hash, normalized_input_hash, rules_version_id,
review_status, reviewed_by, computed_at, as_of
```

La graine est dérivée d'une sérialisation canonique des entrées, de la formule et des paramètres. Les appels aléatoires utilisent un générateur et un algorithme explicitement versionnés. L'ordre des lignes, des marchés et des clés JSON est déterministe.

**Ne pas promettre le bit-à-bit entre environnements différents.** Les calculs flottants, bibliothèques BLAS/LAPACK, architectures CPU et traitements parallèles peuvent produire de légères différences. La reproductibilité bit-à-bit peut être exigée à environnement et dépendances strictement épinglés ; entre environnements, une tolérance numérique documentée et des tests de propriétés sont plus réalistes.

Pour le LLM, conserver la révision exacte du modèle lorsqu'elle est fournie, la requête normalisée, le hash de prompt et la réponse structurée effectivement utilisée. Si le fournisseur ne garantit pas une version immuable, marquer cette limite et ne pas présenter le recalcul futur comme identique.

### 2.4 Sécurité et vie privée

| Menace | Mesure |
|---|---|
| Injection de prompt via les règles | Texte = donnée non fiable ; LLM sans outils ; schéma strict ; **un score bas n'est jamais publié comme « sans risque » sans contrôle** (§6.4) |
| Texte piégé ou multilingue | Texte brut immuable ; copie NFKC **avec table de correspondance des offsets** ; détection des caractères invisibles |
| Citation inventée ou hors sujet | Vérification littérale ; la pertinence est revue séparément |
| Fuite de données wallet vers le LLM | Interdiction technique et tests de non-régression |
| Rejeu SIWE | Nonce à usage unique, domaine, URI, chain ID, expiration ; EIP-1271 pour les comptes contractuels |
| Adresses dans les journaux | Adresse transmise dans le corps des requêtes, jamais dans l'URL ; journaux filtrés |
| **Droit à l'effacement contre stockage immuable** | Le schéma `market.*` n'accepte que des payloads publics filtrés par allowlist ; positions, adresses, paramètres sensibles et prévisions identifiables sont stockés séparément dans `private.*`, chiffrés par sujet et purgeables |
| **Route d'audit exposant des positions** | `/v1/audit` soumise aux mêmes droits que le résultat audité |
| Dépendance compromise ou SDK de trading | Allowlist, SBOM, revue CODEOWNERS |
| Egress | Deny-by-default, liste blanche par **(hôte, méthode HTTP, chemin)** et, pour le RPC, par **méthode JSON-RPC** |

**Séparation cible obligatoire (§3 / `schema_v0.6.sql`) :** `market.*` contient uniquement des champs de marché explicitement autorisés ; `private.*` contient sujets, adresses, snapshots de positions, rapports et prévisions identifiables. Un endpoint public n'est pas automatiquement non personnel : l'ingestion doit projeter une liste de champs autorisés avant de persister son payload. Les objets de marché sont dédupliqués par `content_hash` (`source_content`) et les observations horodatées sont stockées séparément (`source_observation`). Les payloads personnels ont un URI distinct, des paramètres chiffrés et une clé de chiffrement par sujet (`payload_key_id`).

**Limite juridique et opérationnelle :** le *crypto-shredding* n'est pas, à lui seul, une garantie de conformité RGPD ni une preuve automatique d'anonymisation. Il n'est effectif que si toutes les copies des clés (KMS/HSM, sauvegardes, réplications, caches et clés enveloppes) sont maîtrisées et détruites ; les métadonnées restantes doivent être évaluées séparément. La destruction de clé, la purge des pointeurs, la rétention des ciphertexts et la réponse aux demandes d'effacement doivent être orchestrées hors SQL et validées par un juriste/DPO. Aucun identifiant ne doit subsister dans les logs, traces ou paramètres non chiffrés. Le stockage objet des payloads publics doit être versionné/verrouillé (WORM/Object Lock) et le hash SHA-256 revérifié au rejeu : un trigger SQL append-only ne protège pas le contenu externe pointé par `payload_uri`.

**Pourquoi pas « GET seulement » :** le RPC Polygon (`eth_call`, `eth_getLogs`), l'appel au LLM et certaines lectures groupées utilisent POST. La règle porte donc sur l'opération autorisée : par exemple `eth_call` permis, `eth_sendRawTransaction` bloqué par un proxy filtrant.

---

## 3. Modèle de données

Le schéma cible d'installation neuve est `schema/schema_v0.6.sql` pour PostgreSQL 16, complété par `schema/roles_v0.6.sql` (rôles NOLOGIN à moindre privilège, RLS). Il n'est pas une migration automatique du schéma v0.4 ; les données existantes doivent être classifiées avant transfert. Les décisions structurantes :

| Décision | Raison |
|---|---|
| `outcome` porte le token et le côté (±1) | Une référence explicite par issue ; observations de prix rattachées au marché et à la plateforme |
| `source_content` + `source_observation` | Corps rejouable dédupliqué par SHA-256, observation horodatée distincte |
| `market_terms_version` | `tick_size`, frais, unité de collatéral, contrat et base de prix effectifs à `as_of` |
| `rules_version` + `effective_rules` | Versionnage, composition canonique des amendements/contextes et hash effectif |
| `settlement_event` | Historique append-only des règlements proposés, contestés, finaux, révisés ou annulés |
| `logical_constraint` rattachée à des **versions de règles** | Une règle modifiée invalide la contrainte ; `exactly_one` exige une exhaustivité documentée |
| Contrainte `confirmed` impossible sans relecteur | Contrôle en base, pas seulement applicatif |
| `combo` / `combo_leg` | Définitions de combos append-only et versionnées (`definition_version`) ; règle de paiement `unknown` par défaut, jamais supposée |
| `event_platform_ref` + `market.is_other_outcome` | Un événement canonique, exhaustivité documentée et preuve qu'une issue « autre » appartient réellement à un `exactly_one` marqué `has_other` |
| `subject` + `personal_source_snapshot` | Séparation, chiffrement par sujet et rétention des payloads personnels |
| `forecast_assignment` et `forecast_batch` | Assignations, non-réponses, fermeture irréversible et ancrage externe (§6.3) |
| `risk_report_provenance` et `compute_env` | Environnement et manifeste d'entrées de chaque rapport |
| `forecast.p_market_snapshot_id` + `market_terms_version.p_basis` | En base, le prix de référence d'une prévision est vérifié contre la quote archivée et sa convention (`mid`, `bid`, `ask`, `last`) ; pas de benchmark saisi arbitrairement |
| `platform_risk_snapshot` + `platform_exposure_snapshot` | Catalogue de collatéral et exposition observée par plateforme, contrat et unité |
| Triggers `BEFORE TRUNCATE` sur toutes les tables append-only ou à rétention (v0.6) | v0.5 n'avait que des triggers ligne : `TRUNCATE` les contournait |
| Combos : jambes de la même plateforme, au moins 2 jambes au COMMIT (v0.6) | Un combo pouvait mêler des plateformes ou n'avoir aucune jambe |
| Score et `p_market` rattachés au token YES ; `supersedes` borné (v0.6) | `p` est P(YES) : une cote ou un règlement du token NO inversait le score |
| Rôles et RLS (`roles_v0.6.sql`) | Moindre privilège ; RLS Crowd contre les bugs applicatifs ; persistance API liée à `session_user` (0066, SEC-02) |

Le schéma est un **DDL cible pour installation neuve**, pas un script de migration des tables v0.4. `source_content.payload_uri` suppose un stockage objet externe avec Object Lock/versioning et vérification de hash au rejeu. Une contrainte `exactly_one` confirmée couvre l'ensemble des marchés catalogués pour son événement et sa plateforme ; une insertion, un déplacement ou un changement du marqueur « autre » déclenche une nouvelle validation différée. Toute modification de membre ou de version de règles invalide automatiquement la contrainte confirmée et exige une revue avant réactivation. Les règles effectives sont concaténées dans un ordre déterministe (base active, puis contextes triés par `priority`, `valid_from`, `id`) ; le hash porte sur le texte effectif exact en UTF-8. Les ancrages Merkle des lots doivent être recalculés et vérifiés par un service externe : la base contrôle leur présence, leur cardinalité et les transitions, mais ne prouve pas elle-même la vérité de l'ancrage externe.

À compléter avant production : migration d'essai des données v0.4 ; stockage objet WORM et gestion KMS/HSM ; restauration de sauvegarde et test de suppression sur l'infrastructure réelle ; politique de rétention ; hypertables si le volume le justifie ; rapports sur données réellement autorisées ; **borne d'âge de la cote `p_market` à la soumission (décision ouverte, Annexe C)**. Les tests d'intégration PostgreSQL 16 et les rôles sont livrés en v0.6 ; le DDL ne crée toujours pas le stockage, les clés ni l'egress.

---

## 4. Modules

### M1 — Ingestion & normalisation

- Collecte incrémentale, curseurs, rate limits, retries idempotents, détection de trous.
- Source de référence **par champ** : la chaîne pour les soldes de tokens ; l'API pour les métadonnées, carnets et statuts.
- Résolution signataire → wallet de compte, avec type de wallet et niveau de confiance.
- Lecture des positions simples **et combinées** ; netting YES/NO pour le risque seulement, jambes et coûts conservés.
- Versionner les règles, **y compris les précisions publiées après ouverture** ; toute nouvelle version invalide le cache M3 et les contraintes logiques liées.
- Groupes exclusifs (`neg_risk`) à partir de métadonnées explicites, jamais de titres proches. Vérifier l'exhaustivité ; si le fournisseur déclare une issue résiduelle « autre », au moins un membre du groupe doit être marqué `is_other_outcome=true` avant de confirmer `exactly_one`.
- Contrôles de fraîcheur, doublons, unités, correspondance token/issue.
- L'import utilisateur (CSV ou saisie) est un adaptateur de première classe (option B).

**Critères de sortie :** 100 % des positions d'un jeu de wallets de test réconciliées avec la chaîne, combos compris ; zéro écart non signalé ; rejeu depuis `source_content` + `source_observation` avec vérification SHA-256 ; aucun champ personnel dans `market.*` ni les logs publics.

### M2 — Concentration

**Étage 1 — blocs logiques (P1, déterministe).** Relier les marchés par `exactly_one`, `at_most_one`, `implies`, `excludes` (dont les échelles de dates « avant mars ⇒ avant juin »). Chaque composante connexe est un **bloc**. Calculer sa table de paiement (§5.2).

**Étage 2 — indicateur de concentration (P1).** `N_eq` (§5.1) sous l'hypothèse affichée « blocs indépendants entre eux ». Libellé type : *« Si ces 4 blocs sont indépendants, vos 12 positions équivalent à 2,6 paris. »* L'hypothèse fait partie de la phrase.

**Étage 3 — liens déclarés (P2).** L'utilisateur ou un analyste déclare des facteurs communs (« vague républicaine », « Fed restrictive ») ; ils alimentent les scénarios, jamais le chiffre exact. Les liens proposés par LLM restent `semantic_unvalidated`.

**Étage 4 — estimation (recherche).** Deux objets distincts :

- *Co-mouvance des prix* `Δlogit(p)` : données abondantes ; **alimente le risque à horizon (§5.4)**. Ne jamais la convertir en corrélation d'issues.
- *Dépendance des issues* : panel de paires comparables résolues, estimateur du §5.6. Une arête n'est `empirical` qu'avec intervalle, test hors échantillon et stabilité.

### M3 — Signalement d'ambiguïté

**Indice ordinal**, ni probabilité de litige ni de retournement. Critères `s_k ∈ {0 ; 0,5 ; 1}` :

| Critère | Signal d'alerte | `w_k` | Plancher |
|---|---|---|---|
| Source de vérité | Absente, inaccessible, contradictoire | 0,20 | oui |
| Cas limites | Report, annulation, égalité, décès, changement de format | 0,20 | oui |
| Jugement subjectif | Interprétation discrétionnaire | 0,20 | oui |
| Précédents | Litige ou précision sur une clause comparable, avec référence externe | 0,15 | non |
| Deadline | Date, heure, fuseau ou coupure ambigus | 0,10 | non |
| Quantificateurs flous | « significatif », « majeur », « officiellement » | 0,10 | non |
| Auto-référence | Règlement dépendant du marché lui-même | 0,05 | non |

`S = Σ w_k · s_k`. **Règle de plancher :** un critère marqué « oui » à `s_k = 1` impose au minimum le niveau orange. Sans elle, une source de vérité absente ne pèse que 0,20 et peut s'afficher en vert.

- Chaque constat positif cite un extrait littéral avec offset dans le texte brut. Une absence est un constat de couverture, avec le champ recherché.
- Contrôles déterministes en parallèle (fuseau, URL de source, liste de termes flous) ; tout désaccord avec le LLM part en revue.
- `q_i` (probabilité d'incident) reste absent tant que la cible n'est pas définie et calibrée hors échantillon sur un échantillon **incluant les marchés sans incident**.
- Évaluation : double annotation, accord inter-annotateurs avec IC, rappel sur incidents connus, PR-AUC.

### M4 — Moteur de risque

**Entrées :** jambes, quantités, côtés, coûts et frais ; `p_i_ref` avec base de prix, spread, profondeur, fraîcheur ; contraintes logiques ; horizon. Quote unilatérale ou périmée → `unavailable`.

**Quatre calculs, jamais confondus :**

| Calcul | Horizon | Formule | Sortie |
|---|---|---|---|
| Tables de paiement | Résolution | §5.2 | P&L par issue, perte maximale |
| Encadrement | Résolution | §5.3 | `[ES_min ; ES_max]` |
| Mark-to-market | 1 j, 7 j | §5.4 | VaR/ES, contributions |
| Scénarios | Au choix | §5.5 | P&L conditionnel |

**L'horizon est toujours affiché.** Une VaR « à la résolution » d'un portefeuille aux échéances étalées n'est pas comparable à une VaR à 7 jours.

**Risque commun à toutes les positions**, à présenter comme scénario distinct en P1 : exposition par plateforme, jeu de contrats, chaîne et unité de collatéral ; décote de collatéral paramétrée ; gel des retraits ou suspension. La sortie agrège `available`, `locked`, `unsettled`, `gross_units`, valeur USD si le cours du collatéral est disponible, perte sous plusieurs haircuts déclarés et valeur immobilisable. La décote est un scénario de perte de valeur ; la suspension est un scénario de liquidité/immobilisation, pas une perte instantanée déterministe. Ces expositions sont des mesures de quantité observée ; elles ne donnent pas une probabilité de défaillance et aucun risque de plateforme n'est inféré à partir d'une simple corrélation de marchés. Les lignes agrégées doivent partager le même `as_of` ou être séparées par instant : ne jamais sommer silencieusement des prix de collatéral observés à des dates différentes.

**Règlement :** le stress « 50-50 » règle un marché à la fois à 0,50, y compris dans un bloc. Le moteur doit appliquer le paiement fractionnaire aux jambes concernées et refuser un combo lorsque sa règle de paiement fractionnaire n'est pas confirmée.

**Convention VaR/ES :** §5.3. Contributions négatives (couvertures) affichées à part.

### M5 — Crowd (recherche)

- Consensus **ancré au marché** (§5.7) : sans preuve, il est égal au marché.
- Marchés **assignés** (tirage), pas choisis : sinon le score récompense la sélection.
- Contributeurs invités et vérifiés ; pas de rémunération à la prévision ; détection de soumissions identiques.
- Workflow aveugle : §6.3.
- Aucune activation dans le produit avant le nombre de blocs du §5.8.

### M6 — Calculateur de taille (recherche)

- Entrées saisies par l'utilisateur : probabilité, coût du token acheté, bankroll, **exposition déjà détenue sur le même bloc**. Le module ne lit aucun wallet.
- Sortie : « simulation indicative sur hypothèses saisies ; pas un ordre ».
- Activation : G2 **et** borne inférieure de l’IC bootstrap par blocs à 95 % du BSS out-of-sample après coûts strictement positive, avec `β > 0` stable (§5.7).

---

## 5. Formules

> Chaque formule est versionnée et testée. Implémentation de référence : `polyrisk.formulas`. Convention : `s_i = +1` si le token détenu est YES, `−1` si NO ; quantités `q_i ≥ 0`.

### 5.1 Nombre équivalent de paris indépendants (`N_eq`)

```text
x_i   = q_i × sqrt(p_i (1 − p_i))        # risque autonome de la ligne
C_ij  = s_i × s_j × φ_ij                 # φ : corrélation des issues YES
N_eq  = (Σ x_i)² / (xᵀ C x)
```

C'est le carré du ratio de diversification [S15], de même forme que `N_eff_signal` (§5.7).

**Pourquoi l'ENB de la v0.3 est abandonné.** Calculé sur les composantes principales, il saute dès qu'apparaît une corrélation infime : cinq positions égales donnent 5,00 à `ρ = 0`, mais **1,00 à `ρ = 0,000001` et 1,00 à `ρ = −0,01`**, car tout le portefeuille se projette sur le premier vecteur propre. La variante à torsion minimale évite ce saut mais donne 2 pour deux positions identiques (par symétrie).

| `ρ` commun, 5 positions égales | 0 | 0,001 | 0,01 | 0,5 | 1 |
|---|---|---|---|---|---|
| ENB v0.3 | 5,00 | 1,00 | 1,00 | 1,00 | 1,00 |
| `N_eq` | 5,00 | 4,98 | 4,81 | 1,67 | 1,00 |

**Propriétés testées :** continu en `φ` ; 1 pour des paris identiques ; `n` pour `n` paris indépendants de même risque ; invariant si une ligne est scindée en deux ; entre 1 et `n` si toutes les `C_ij ≥ 0`.

**Statuts :** `net_hedge` si `N_eq > n` (afficher « couverture nette », pas un nombre) ; `fully_hedged` si la variance est nulle ; `undefined` si aucune ligne risquée.

**Limite :** mesure fondée sur la variance. Un favori à 0,97 a une faible variance mais peut perdre presque toute sa mise : toujours afficher l'ES (§5.3) à côté.

### 5.2 Blocs logiques et tables de paiement

Pour un bloc de `n ≤ 16` marchés, le noyau énumère les états YES/NO admissibles sous les contraintes logiques, puis calcule le paiement par état :

```text
P&L(état) = Σ_jambes q × (paiement_du_token(état) − coût)
          + Σ_combos q × paiement_combo(état) − coût_combo
perte_max = − min_état P&L(état)
```

- La table de P&L et la perte maximale ne nécessitent aucune probabilité.
- Contraintes admises : `implies`, `excludes`, `at_most_one`, `at_least_one`, `exactly_one`.
- Une contrainte `exactly_one` ne peut être `confirmed` que si l'exhaustivité est documentée (`explicit_complete` ou présence explicite d'une catégorie `other`). Une exhaustivité inconnue interdit la confirmation.
- Une contrainte confirmée est liée aux versions précises des règles. Une modification de règles l'invalide avec un motif conservé ; elle ne devient pas silencieusement une nouvelle contrainte.
- Les paiements de règlement peuvent être fractionnaires. `payout_yes` dans `[0,1]` est une entrée de paiement, et le token NO reçoit le complément `1 − payout_yes` lorsque le contrat est effectivement binaire et complémentaire.
- Un combo requiert une règle de paiement explicite et documentée (`all_or_nothing` ou `product`). Une règle `unknown`, une règle non reconnue ou un combo à paiement fractionnaire non confirmé entraîne `unavailable`, jamais un paiement supposé.
- Les règlements sont historisés comme événements (`proposed`, `challenged`, `final`, `revised`, `voided`). Un litige ne remplace jamais le règlement antérieur.
- Quotes incohérentes avec les contraintes : conserver les données sources, émettre une anomalie et calculer séparément une projection de marges si elle est demandée (§5.6 bis ci-dessous).
- Une implication n'est pas encodée par `ρ = 1` dans une matrice globale : les états logiques sont traités directement.

### 5.3 VaR, ES et encadrement sans corrélation

Pour une distribution discrète, l'ES utilise la correction de masse à la VaR :

```text
ES_α = [ E(L × 1{L > VaR_α}) + VaR_α × (P(L ≤ VaR_α) − α) ] / (1 − α)
```

Exemple : un token acheté 0,97 avec `p = 0,97` a `VaR_95 = −0,03` et `ES_95 = 0,57`. La moyenne conditionnelle naïve sur `L ≥ VaR` ne convient pas lorsqu'une masse de probabilité se trouve à la VaR.

**Encadrement sans matrice de corrélation.** On optimise l'ES sur toutes les lois jointes `π` compatibles avec les marges `p_i` et les états admissibles :

```text
ES_max = max_{π,q} Σ_s q_s L_s
         sous contraintes : π est une loi admissible de marges p ; Σq=1 ; 0≤q_s≤π_s/(1−α)
ES_min = min_t [ t + min_π E_π[(L−t)+]/(1−α) ]
```

- Pour deux positions YES à 0,50 et coût 0,50, l'intervalle de l'exemple de référence est `[0 ; 1]`. Avec une contrainte `excludes`, il peut se réduire à `[0 ; 0]`.
- **`ES_min` n'est pas additive entre blocs.** Il est interdit de sommer les `ES_min` calculées bloc par bloc. Contre-exemple : deux pertes binaires indépendantes en marge à 0,50 peuvent être couplées de façon antithétique ; l'ES minimale du portefeuille joint vaut 0, alors que la somme des ES minimales marginales vaut 1.
- Pour des positions simples additives, sans combo, l'espérance de perte `E[L]` est déterminée par les marges et fournit une borne inférieure universelle `ES_α ≥ E[L]`. Cette borne peut être agrégée entre blocs dans ce seul cas. Pour les combos, l'espérance peut dépendre de la loi jointe : ne pas appliquer cette simplification.
- Sans contrainte logique ni combo, `ES_max` est exactement la somme des ES individuels (couplage comonotone) ; utiliser le raccourci analytique plutôt qu'un PL.
- Au-delà de 16 marchés, une borne `ES_max` par sous-additivité peut être publiée en sommant les bornes par bloc. Ne jamais agréger `ES_min` de cette façon.
- `ES_min` est publié seulement jusqu'à la limite de niveaux de perte du moteur. La réponse doit distinguer `computed`, `too_many_loss_levels`, `time_budget_exceeded` et `solver_error` ; `null` seul n'est pas un statut acceptable.
- Toute résolution LP vérifie `success`, `status`, la faisabilité des marges et le budget temps. Un solveur incomplet ne fournit pas un chiffre partiel présenté comme exact.
- La largeur `[ES_min ; ES_max]` est une information centrale : elle mesure l'effet de la dépendance non identifiée.
- **Agrégation (v0.6, `portfolio_es_bounds`).** Les blocs sont les composantes connexes des contraintes et des combos (`logical_blocks`). `ES_max(portefeuille) = Σ ES_max(blocs)` (couplage comonotone des blocs, vérifié contre le PL sur la table jointe complète) ; `ES_min` n'est publiée que s'il y a un seul bloc actif, sinon `non_additive_across_blocks` ; `Σ min E[L]` fournit un plancher valide. Un bloc de plus de 16 marchés rend l'agrégat `unavailable`, jamais une somme partielle.
- **Contre-exemple mesuré de non-additivité :** deux YES à 0,50 (q = 10, coût 0,50), α = 0,5 : chaque bloc a ES = 5, `ES_max` du portefeuille = 10, `ES_min` = 0 (couplage antithétique).
- **Coût mesuré de `ES_min`** (quantités entières génériques, budget 30 s) : n = 8 → 0,07 s ; 10 → 0,31 s ; 12 → 1,57 s ; 14 → 11,95 s ; 16 → `time_budget_exceeded`. Avec le budget par défaut de 5 s, `ES_min` est en pratique indisponible à partir de 14 marchés ; `ES_max` reste calculée.
- **VaR et tolérance flottante (v0.6, F-01) :** 10 atomes de 0,1 donnent `cumsum[8] = 0,8999999999999999 < 0,9` ; sans tolérance la VaR 90 % sautait d'un atome (8 attendu, 9 renvoyé). L'ES était robuste.

### 5.4 Risque à horizon (mark-to-market)

```text
Δ_t       = vecteur des Δlogit(p) historiques, alignés sur une grille temporelle fixe
p_i,t+h   = sigmoid(logit(p_i) + Δ_i,t + a_i)
            avec a_i tel que E[p_i,t+h] = p_i
P&L_t     = Σ_i s_i q_i (p_i,t+h − p_i)
```

- Les entrées doivent être alignées en colonnes sur les mêmes marchés, finies, suffisamment nombreuses et débarrassées des ticks périmés. Un désalignement de forme, un historique trop court ou une probabilité au bord `[0,1]` donne `unavailable`.
- Le recentrage martingale est non linéaire : il modifie la forme des marginales, pas seulement leur moyenne. Le moteur publie chaque `a_i`, `max_i |a_i|`, la fenêtre et le statut du recentrage.
- Tant qu'un seuil de matérialité de `|a_i|` n'a pas été calibré et versionné, le résultat recentré est `unvalidated`. Quand un seuil est adopté, un dépassement reste `unvalidated`.
- Le rapport montre séparément la distribution historique brute et celle après recentrage. La VaR/ES recentrée ne doit pas être présentée comme une VaR historique brute.
- Un marché susceptible de se résoudre avant `t+h` est traité par sa table de paiement et un scénario de saut ; l'historique de prix ne capture pas ce saut.
- Fenêtres non chevauchantes pour les tests de couverture. Les prix de marché utilisés doivent être horodatés, avoir une base (`mid`, `bid`, `ask`, `last` ou `user`) et un statut de fraîcheur explicite.

### 5.5 Scénarios, copules et stress

- **Scénario déclaré** : l'utilisateur fixe explicitement les probabilités conditionnelles ou le facteur commun ; le résultat est étiqueté `scenario_only`.
- **Copule gaussienne** : `Z ~ N(0,R)`, `I_i = 1[Z_i ≤ Φ⁻¹(p_i)]`.
- **Copule t** : `T = Z / sqrt(W/ν)` avec un seul `W ~ χ²_ν` commun par tirage et seuils `t_ν⁻¹(p_i)`. À `p_i=0,5`, les issues gaussiennes et t sont identiques pour les mêmes latents ; cette comparaison n'informe que pour des marges éloignées de 0,5.
- **Stress adverse** : `R_δ = (1−δ)R + δssᵀ`, `δ ∈ {0,0.25,0.5,1}`. La matrice doit rester symétrique, de diagonale 1 et PSD.
- À `δ=1`, la matrice est dégénérée de rang 1. Le moteur utilise une table exacte à un facteur latent, sans Cholesky ni Monte Carlo : tri des seuils `Φ⁻¹(p_i)` et `−Φ⁻¹(p_i)`, puis calcul exact des masses d'intervalle.
- La CDF bivariée traite explicitement `ρ=−1`, `ρ=0` et `ρ=1`. Les valeurs hors de `[-1,1]` sont rejetées. Pour `|ρ| > 0,995`, le noyau utilise une intégration 1D dans les coordonnées somme/différence, avec réflexion pour `ρ < 0`, afin de ne pas manquer une couche de bord étroite ; pour les autres valeurs, il utilise une quadrature de Gauss-Legendre vectorisée. Les contrôles incluent `Φ₂(0,0;ρ)=1/4+asin(ρ)/(2π)`, les bornes de Fréchet et la symétrie.
- Une matrice estimée non PSD n'est pas acceptée telle quelle. Une projection de Higham peut être proposée par une fonction explicite, avec statut `repaired`, distance de Frobenius, valeurs propres avant/après et paramètres de convergence. Les résultats après réparation sont distingués des données non réparées.
- Le stress de la v0.3, `(1−δ)R + δJ`, rapproche les issues YES et **réduit** le risque d'un portefeuille mêlant YES et NO :

| P(perdre les deux), YES A + NO B, `p = 0,5` | `δ = 0` | `δ = 0,5` | `δ = 1` |
|---|---|---|---|
| v0.3 (`J`) | 25 % | 17 % | **0 %** |
| v0.4+ (`s sᵀ`) | 25 % | 33 % | 50 % |

- `simulate_outcomes` (v0.6) : copules gaussienne et t, graine fixe, matrice PSD de rang déficient acceptée (stress `δ = 1`). Contrôlé contre `bvn_cdf` (écart < 4 erreurs-types) ; la copule t a des marges exactes et une queue conjointe plus lourde. `n_equiv_stability` mesure `N_eq` sous perturbation des prix et de `φ` (réparation Higham signalée).
- **Coût de la table exacte à `δ = 1` :** elle contient jusqu'à n+1 états de n marchés, donc **O(n²)** (v0.5 annonçait O(n log n), inexact). Mesuré : n = 10 000 en 0,11 s ; n = 40 000 en 1,6 s. Validée contre un Monte Carlo de 10⁶ tirages (écart < 4·10⁻³).
- Séparer l'erreur Monte Carlo, réductible par le nombre de tirages, de l'incertitude de modèle, qui ne disparaît pas avec davantage de tirages.

### 5.6 Estimation de la dépendance des issues (recherche)

Pour une paire binaire avec marges connues, la loi jointe a un seul degré de liberté : la probabilité conjointe `P(YES_1,YES_2)` identifie directement la corrélation des payoffs `φ`. La corrélation latente `ρ` n'est identifiée qu'après adoption d'une hypothèse de copule, ici gaussienne.

**Interprétation impérative : `ρ` est un paramètre de parcimonie du modèle gaussien, pas une quantité vraie observée sans hypothèse.** Il sert à mettre en commun des paires ayant des marges différentes ; `φ` reste l'objet directement associé aux payoffs binaires.

Estimation par pseudo-vraisemblance, chaque paire gardant ses propres probabilités ex ante :

```text
ρ̂ = argmax_ρ Σ_j log P(y_1j, y_2j | p_1j, p_2j, ρ)
```

- Les issues fractionnaires (`0,50`) ne sont pas castées en booléen : elles sont exclues de ce modèle binaire ou analysées dans un modèle de règlement distinct.
- Si plusieurs paires partagent un événement, les intervalles sont calculés par bootstrap de blocs entiers, pas par un IC qui suppose des paires indépendantes.
- Le rapport indique `ci_method`, nombre de paires, nombre de blocs et censures gauche/droite. Une borne atteinte par la limite numérique est affichée `censored`, jamais comme une borne estimée ordinaire.
- Un balayage grossier de vraisemblance précède l'optimisation locale afin d'éviter les plateaux numériques de clipping.
- Tant que le nombre de blocs comparables et la largeur d'IC ne satisfont pas les seuils fixés avant backtest, cette estimation n'entre dans aucun chiffre de risque principal.

**Précision atteignable** (IC 95 %, marges uniformes sur [0,2 ; 0,8], `ρ = 0,3` ; pour `p = 0,5`, `φ = (2/π) asin ρ`) :

| Paires comparables indépendantes | 30 | 100 | 400 |
|---|---|---|---|
| Demi-largeur sur `ρ` | ± 0,50 | ± 0,30 | ± 0,15 |

**Mesures v0.6 sur le module** : à n = 150, `ρ = 0,3`, 150 répliques : couverture de l'IC profilé 92 %, biais +0,004, écart-type 0,138. À n = 1 500, `ρ = ±0,7`, 60 répliques : biais −0,001 / +0,004, écart-type 0,025, couverture 98 %. Le maximum de vraisemblance du module coïncide avec un optimiseur indépendant (`scipy.multivariate_normal`) à 10⁻⁸ près. Bootstrap par blocs (80 blocs, 400 paires) : 11 s. Conséquence : sans plusieurs centaines de paires réellement comparables, la corrélation estimée n'entre dans aucun chiffre principal ; le §5.3 la remplace.

### 5.6 bis Réconciliation des marges sous contraintes

Quand les prix observés violent une contrainte logique (par exemple `p_A + p_B > 1` sous `excludes`), POLYRISK conserve les quotes brutes et peut proposer une seconde distribution de marges :

```text
(p_adj, distance, status) = reconcile_marginals(p_observed, admissible_states, method="L1")
```

La méthode v0.5 projette les marges sur l’enveloppe convexe des états admissibles par programme linéaire L1 pondéré. Les champs obligatoires sont `p_observed`, `p_adjusted`, `distance_l1`, `method`, `solver_status` et `as_of`. `p_adjusted` n’écrase jamais le prix de marché et ne doit pas être mélangé au benchmark sans consentement explicite de l’utilisateur.

### 5.7 Consensus ancré au marché (recherche)

```text
u_ij    = logit(p_ij) − logit(p_mkt à la soumission de i)
ū_j     = Σ_i w_i u_ij / Σ_i w_i
p_final = sigmoid(logit(p_mkt,j) + β × ū_j)
```

- `β=0` redonne le prix de marché. Si la somme des poids est nulle ou si aucun avis exploitable n'est disponible, le système impose `β_effectif=0` et revient au marché ; aucune division par zéro n'est permise.
- `β` est estimé en walk-forward par régression logistique avec `logit(p_mkt)` en offset et pénalisation vers 0. `β` est un paramètre du modèle, pas une preuve de performance.
- Poids de départ `w_i=1`. Les poids de compétence éventuels sont calculés uniquement sur les données antérieures, avec rétrécissement et par domaine.
- Le clipping tient compte du `tick_size` du marché : `lo=max(base_clip,tick_size)` et `hi=min(1−base_clip,1−tick_size)`. Le clipping exact appliqué et le nombre de prévisions touchées sont journalisés. Si `tick_size` est inconnu et qu'une valeur devrait être rabattue aux bornes, le noyau refuse le calcul ; une probabilité déjà dans l'intervalle de base reste inchangée.
- `N_eff_signal=(Σw)²/(wᵀR_signal w)` est une mesure de diversité des signaux. Elle ne remplace pas la matrice de corrélation des erreurs, la calibration individuelle ou les blocs d'indépendance.
- Gate M6 : un `β` ponctuellement positif ne suffit pas. Le BSS out-of-sample après coûts doit avoir une borne inférieure d'IC bootstrap par blocs à 95 % strictement positive, avec coefficient `β` positif et stable dans les fenêtres de validation.

### 5.8 Scoring et puissance statistique

```text
Brier_i   = Σ_j a_j (p_ij − o_j)² / Σ_j a_j
BSS_i     = 1 − Brier_i / Brier_mkt,i
BSS_shr,i = n_eff / (n_eff + n0) × BSS_i
```

`n_eff` compte des blocs d'événements indépendants ; chaque lot conserve les marchés assignés et les non-réponses. Les poids sont calculés avec les seules observations antérieures.

**Plancher analytique optimiste** (test unilatéral 5 %, puissance 80 %, prévisionniste connaissant la vraie probabilité) :

```text
n ≈ 4 (z_0,95 + z_0,80)² × (1 − BSS) / BSS
```

| BSS | 1 % | 2 % | 5 % | 10 % |
|---|---:|---:|---:|---:|
| Blocs indépendants | 2 449 | 1 212 | 470 | 223 |

Le seuil `n_i ≥ 30` de la v0.3 est abandonné. Simulation v0.6 (marché et prévision = vérité + bruit logit indépendant de même écart-type, p vraie ∈ [0,1 ; 0,9], 40 000 répliques) : un contributeur **sans compétence** affiche un BSS > 5 % dans 20 % (bruit 0,25), 33 % (0,5) ou 40 % (1,0) des cas sur 30 événements, et encore 21 % sur 100 et 12 % sur 200 événements (bruit 0,5). Le chiffre de 28 % de la v0.4 dépendait de paramètres non conservés : il est remplacé par cette plage mesurée. Fonctions : `brier`, `bss` (None si le marché est parfait), `bss_shrunk`.

Ce calcul est un plancher, pas un plan d'échantillonnage final. La décision produit utilise une simulation de puissance intégrant : distribution réelle des prix, bruit de prévision, taux de non-réponse, hétérogénéité par domaine, design effect résiduel et dépendance entre blocs. Si `n_eff` compte déjà des blocs indépendants, ne pas appliquer une seconde fois un design effect sur les mêmes grappes. Toute inflation de planification est explicitement documentée et non présentée comme une observation.

### 5.9 Edge, Kelly et incertitude (recherche)

Toujours du côté **acheté** `s`, avec le coût de **ce** token (VWAP à l'ask + frais) :

```text
edge_s = (p_s − c_s) / c_s
f*_s   = max(0, (p_s,prudent − c_s) / (1 − c_s))
f_used = min( λ × f*_s, cap_liquidité, cap_bloc − exposition_déjà_saisie, cap_absolu )
p_YES,prudent = Q_0,05(p_YES) ; p_NO,prudent = 1 − Q_0,95(p_YES)
```

- **Exemple vérifié** : avec YES à 0,38 / 0,40, un NO coûte 0,62 et non 0,60 ; à `p_NO = 0,65` et `λ = 0,25`, la taille est 1,97 %, pas 3,125 % (+58 % si l'on se trompe de côté).
- Le prix d'achat YES et le prix d'achat NO sont deux VWAP distincts, frais inclus. `c_NO` ne se déduit pas d'un mid YES lorsque le spread ou la profondeur diffèrent.
- `p=0/1`, tick size absent, carnet périmé, profondeur insuffisante ou incertitude non calibrée donnent `unavailable`, pas un sizing positif.
- `c` dépend de la taille : un sizing qui utilise un VWAP dépendant de la quantité doit résoudre un point fixe avec garde de convergence et de monotonie.
- Pour des paris liés, l'objectif de recherche est le Kelly joint sur une distribution d'états documentée : maximiser `Σ_s π_s log(1 + P&L_s(x)/W)` sous contraintes de budget, d'exposition et de positivité de richesse dans tous les états retenus. Ce calcul n'est pas livré en v0.5 : il ne doit pas être approché par la somme de Kelly individuels.
- Le Kelly joint requiert une loi jointe ou un ensemble de lois prudent. L'intervalle d'ES seul ne définit pas les probabilités nécessaires à l'espérance logarithmique.
- Les caps restent des paramètres d'essai, non des recommandations. M6 demeure désactivé jusqu'à G2 et au passage du gate statistique §5.7.

### 5.10 Rendement sur capital immobilisé

```text
frais_unitaires  = taux × p_exec × (1 − p_exec)          # taker
c_s              = VWAP_ask + frais_unitaires
r_espéré_période = p_s / c_s − 1
r_si_gagne       = 1 / c_s − 1
r_annualisé      = r_espéré_période × 365 / jours
```

- Implémenté en v0.6 : `unit_cost`, `expected_return`, `return_if_win`, `annualised_return` (None sous 7 jours). Exemple : `c = 0,95`, `p = 0,97`, 30 j → 25,6 %.
- Comparer à un taux sans risque affiché.
- Annualiser seulement au-delà d'un seuil de durée (7 jours à valider).
- Délais de règlement : courbe de survie avec censure à droite et causes concurrentes ; afficher le P90 et le scénario de litige.

### 5.11 Liquidité de sortie et valeur de liquidation

1. **D'abord les sorties sans carnet** : paires YES+NO (fusion à 1) et, pour les groupes `neg_risk`, conversions disponibles. POLYRISK les chiffre, ne les exécute pas.
2. Puis parcourir les **bids** du token détenu :

```text
valeur_liquidation = Σ_i VWAP_sell,i × Q_i − frais
slippage           = (mid − VWAP_sell) / mid
DDL                = Q / (volume_journalier_médian × participation_max)
profondeur(s)      = quantité exécutable avec slippage ≤ s
```

Carnet vide, périmé ou croisé → `unavailable`. Volume nul → `DDL` indisponible. Drapeaux `exit_partial` (< 100 % exécutable au seuil) et `exit_very_illiquid` (< 10 %). La profondeur instantanée ne garantit pas la liquidité future, en particulier au moment d'une nouvelle.

Implémenté en v0.6 (`liquidation_value`, `depth_at_slippage`, `days_to_liquidate`, `merge_pair_value`, `book_status`). Un âge de carnet inconnu alors qu'un seuil de fraîcheur est exigé donne `stale`, jamais un feu vert. Le slippage est calculé niveau par niveau : seuls les niveaux à slippage ≤ seuil sont exécutables.

### 5.12 Jeu de référence (`pytest -q`)

| Test | Entrée | Attendu |
|---|---|---|
| Continuité `N_eq` | 5 positions, `ρ` = 0 ; 1e-6 ; 0,001 ; 0,5 ; 1 | 5 ; 5 ; 4,98 ; 1,67 ; 1 |
| Non-régression | ENB v0.3, `ρ = 1e-6` | reproduit le saut 5 → 1 |
| Blocs et tailles | 2 blocs de 2 identiques ; `q = (3,1,1)` indépendants | 2 ; 25/11 = 2,27 |
| Couvertures | positions opposées | `fully_hedged` / `net_hedge` |
| Propriétés | `hypothesis` | bornes et invariance par scission |
| Groupe exclusif | NO sur 3 issues | P&L identique dans tous les états |
| Implication, combo | `A ⇒ B` ; combo à 2 jambes | état interdit absent ; paiement tout ou rien |
| ES à atome | `p = c = 0,97` | VaR −0,03 ; ES 0,57 |
| Encadrement | 2 YES à 0,5, avec puis sans `excludes` | `[0 ; 0]` puis `[0 ; 1]` ; marges incohérentes rejetées ; ES_min non additive |
| Stress adverse | YES + NO | double perte croissante avec `δ` ; table exacte à `δ=1` |
| Copule | `p = 0,5`, `ρ = 0,8` | `P(deux YES) = 0,397584` |
| Tétrachorique | `p = (0,2 ; 0,7)`, `ρ = 0,7012` | `φ = 0,30` |
| t à `p = 0,5` | mêmes tirages latents | issues identiques à la gaussienne |
| Horizon | queues épaisses | `E[P&L] = 0` |
| Estimateur `ρ` | 4 000 paires simulées | `ρ = 0,5` retrouvé |
| Kelly NO | YES 0,38/0,40 | 1,97 % (et non 3,125 %) |
| Frais, rendement | 100 tokens à 0,5, taux 0,05 ; `c = 0,95`, `p = 0,97`, 30 j | 1,25 ; 25,6 % |
| Consensus | avis 0,70 et 0,60, marché 0,40 | `β = 0` → 0,400 ; `β = 1` → 0,652 |
| Puissance | BSS 1, 2, 5, 10 % | 2449 ; 1212 ; 470 ; 223 |
| VaR à atomes (F-01) | 10 atomes de 0,1, α = 0,9 | VaR 8 ; ES 9 |
| bvn contre scipy | 14 valeurs de ρ dont ±0,995, ±0,999999, grille 9×9 | écart < 2·10⁻⁸ |
| ES_min contre force brute | 5 configurations, sommets du polytope | égalité à 10⁻⁶ ; ES_min non additive |
| ES_max d'un portefeuille | somme des blocs contre PL complet | égalité à 10⁻⁶ |
| Higham | exemple de Higham (2002) | 0,7607 ; 0,1573 |
| Kupiec / Christoffersen | contre vraisemblance binomiale indépendante ; iid | égalité 10⁻¹⁰ ; rejet iid ≈ 5 % |
| Copule simulée | 4·10⁵ tirages | marges et paires à 4 erreurs-types de `bvn_cdf` |
| Liquidité | carnet vide / croisé / périmé ; propriétés (hypothesis) | `unavailable` ; VWAP borné par les prix |
| Contrats d'entrée | 34 entrées invalides | `ValueError` |
| PostgreSQL 16 | 75 tests : append-only, TRUNCATE, versions, hash, plateformes, contraintes, pipeline de prévisions, effacement, rôles/RLS, propriétaire non superutilisateur | tous verts sur v0.6 ; 19 cas rouges sur v0.5 |

Exécution : `pytest -q tests` → 222 réussis en ~50 s (PostgreSQL 16 et droits root requis pour `tests/integration`, sinon ignorés). Dépendances : numpy 2.5, scipy 1.18, pytest, hypothesis.

---

## 6. Workflows

### 6.1 Parcours utilisateur

```mermaid
flowchart LR
    U[Saisir ou importer un portefeuille] --> N[Normalisation]
    W[Connecter un wallet + SIWE] --> D[Dériver le wallet de compte depuis le signataire] --> N
    N --> B[Blocs logiques]
    B --> R1[Issues et perte maximale]
    B --> R2[Intervalle d'ES]
    N --> R3[Liquidité et immobilisation]
    N --> R4[Alertes de règles]
    N --> R5[Horizon et scénarios]
```

- Aucune signature de transaction n'est jamais demandée.
- Le signataire SIWE n'est généralement pas l'adresse qui détient les tokens : dériver et vérifier le wallet de compte selon son type (Deposit, Proxy, Safe).
- **À tester tôt :** les comptes créés par e-mail ou Google peuvent-ils signer un message sans friction rédhibitoire ?
- SIWE prouve le contrôle technique d'une adresse, pas le consentement RGPD.
- Un aperçu ponctuel d'une adresse non vérifiée n'est proposé qu'après avis juridique.

### 6.2 Pipeline nocturne

```mermaid
flowchart TB
    T0["02:00 Cron"] --> T1["Backfill prix J-1"]
    T1 --> T2["Réconciliation chaîne : soldes et combos"]
    T2 --> T3["Màj des co-mouvances de prix (Δlogit)"]
    T3 --> T4{"Nouveaux marchés ou règles modifiées ?"}
    T4 -->|oui| T5["Assainissement + LLM parse règles, cache par version"]
    T5 --> T6["Revue humaine : signal, plancher, désaccord ou échantillon"]
    T4 -->|non| T7
    T6 --> T7["Invalider les contraintes liées aux règles modifiées, puis recalculer les rapports explicitement autorisés"]
    T7 --> T8["Backtest horizon : couverture sur fenêtres non chevauchantes"]
    T8 --> T9["Recherche isolée : Brier des marchés résolus, β en walk-forward"]
    T9 --> T10["Snapshot versionné + alertes sur wallets contrôlés"]
```

### 6.3 Soumission aveugle

```mermaid
sequenceDiagram
    participant S as Système
    participant A as Analystes
    participant M as Marché

    S->>A: Lot de marchés assignés, clôture T
    A->>S: p, thèse, falsificateurs (prix de marché horodaté joint)
    S-->>A: Reçu horodaté, hashé côté serveur
    Note over S: Aucun avis visible. Le lot se ferme à l'échéance T, sans fermeture anticipée par quorum en v0.5
    S->>S: Ancrage de la racine Merkle chez un tiers
    S->>A: Révélation simultanée
    M-->>S: Règlement (paiement dans [0, 1])
    S->>S: Scores, puis β et poids en walk-forward
```

- Après révélation, aucune nouvelle soumission n'entre dans le lot ; une révision est un nouvel enregistrement et l'original reste scoré.
- Le reçu SHA-256 est calculé par le trigger après horodatage serveur et lie la prévision, les empreintes des textes chiffrés, la quote, le `p_basis`, le hash de règles effectives et la version de conditions économiques. La racine Merkle est construite sur toutes les assignations : hash de reçu pour une réponse, feuille canonique de non-réponse sinon. Un hash détenu par l'opérateur ne prouve pas l'absence d'antidatage : l'ancrage externe rend l'altération détectable.
- Pas de classement public avant résolution.

### 6.4 Revue d'une sortie LLM

```mermaid
stateDiagram-v2
    state "Assainissement" as A
    state "Inférence" as I
    state "Contrôles" as C
    state "Revue humaine" as H
    state "Publié (relu)" as P
    state "Publié non relu : aucun signal détecté" as U

    [*] --> A
    A --> H: texte suspect
    A --> I
    I --> C
    C --> I: JSON ou citation invalide (2 essais max)
    C --> H: échec, signal positif, plancher, ou désaccord avec les règles déterministes
    C --> U: aucun signal des deux côtés
    U --> H: échantillon aléatoire ou signalement
    H --> P
```

La v0.3 auto-publiait les scores bas. Or une injection réussie ou un oubli du modèle produit justement un score bas, sans aucune citation à vérifier. `U` s'affiche en **gris**, jamais en vert. Le cache conserve le statut de revue avec le résultat.

---

## 7. Roadmap

Trois portes : **G0** droits sur les données et choix de l'option (§0.1) ; **G1** avant tout utilisateur réel (RGPD, CGU, filtrage éventuel selon avis) ; **G2** avant lancement public, offre payante et M6.

Les durées sont indicatives : la v0.3 ne précisait ni équipe ni budget, à fixer avant de s'engager sur des dates.

| Phase | Semaines | Livrable | Sortie mesurable | Arrêt |
|---|---|---|---|---|
| **P0 Portes et découverte** | 0–3 | Demande écrite aux plateformes ; avis juridique de cadrage ; 5 à 10 entretiens avec rapport fait à la main sur positions et prix fournis par les volontaires | Option G0 choisie ; 3 volontaires sur 10 demandent à recommencer | Aucun droit praticable et option B sans intérêt pour les volontaires |
| **P1 Moteur exact** *(après G1)* | 4–9 | Import + (si G0-A) lecture wallet et combos ; blocs, tables, `N_eq`, exposition plateforme/collatéral, liquidité et immobilisation | Jeu de référence vert ; métriques déterministes p95 < 5 s pour 50 positions ; 5 utilisateurs cibles, 2×/semaine. L'intervalle ES est servi seulement dans son budget et ses limites cardinalité/niveaux ; sinon `unavailable` explicite | Aucun retour après 4 semaines |
| **P2 Horizon et scénarios** | 10–14 | VaR/ES 1 j et 7 j, scénarios déclarés, stress adverse | Couverture non rejetée sur fenêtres non chevauchantes, puissance indiquée | Couverture rejetée après 2 itérations |
| **P3 Règles** | 15–19 | M3 + revue humaine | Accord inter-annotateurs avec IC ; rappel sur incidents connus ; 100 % des citations valides | Résultats instables après 2 itérations |
| **P4 Offre Pro** *(après G2)* | 20+ | API, alertes sur wallets contrôlés, exports | 3 clients payants récurrents | — |

**Périmètre exact et latence :** l'objectif p95 < 5 s à 50 positions concerne ingestion, normalisation et métriques déterministes. Il ne garantit pas la résolution de tous les programmes linéaires d'`ES_min`. L'énumération est limitée à 16 issues distinctes par bloc, l'`ES_min` à 512 niveaux de perte et au budget temps configuré par rapport. Hors limite, la borne concernée est renvoyée avec un statut explicite ; aucun résultat incomplet n'est maquillé en résultat exact.

**Piste de recherche (parallèle, sans date de livraison)**

| Sujet | Condition de passage en produit |
|---|---|
| Collecte shadow du crowd (dès P2) | Blocs résolus ≥ valeur du §5.8 pour le BSS visé |
| Dépendance des issues | Demi-largeur de l'IC sur `ρ` sous un seuil fixé à l'avance, stable hors échantillon |
| M6 sizing | G2 ; BSS out-of-sample après coûts avec borne inférieure de l'IC bootstrap par blocs à 95 % > 0 ; `β > 0` stable sur fenêtres de validation ; analyse de puissance satisfaite |

À titre d'ordre de grandeur : détecter un BSS de 2 % demande 1 212 blocs, soit près de deux ans à 12 blocs indépendants résolus par semaine. Les phases P4 et P5 de la v0.3 (semaines 17 à 30) n'étaient pas atteignables.

---

## 8. Validation & backtest

| Objet | Protocole |
|---|---|
| Tables de paiement | Comparer aux règlements réels ; recenser toute contrainte violée au règlement |
| VaR/ES à horizon | Kupiec et Christoffersen (`kupiec_pof`, `christoffersen_independence`, `christoffersen_cc`) sur fenêtres non chevauchantes ; sévérité au-delà de la VaR ; IC et puissance |
| Risque à la résolution | Pas de Kupiec sur un portefeuille unique et discret : calibration des probabilités d'événements de perte annoncées, PIT randomisée sur de nombreux portefeuilles figés à l'avance |
| Encadrement | Comparer la sévérité empirique de la fraction de pertes la plus défavorable (tail mean) à `[ES_min ; ES_max]`, avec IC bootstrap par blocs ; suivre la largeur de l'intervalle. La fréquence des dépassements est un test de VaR, pas un test d'ES |
| `N_eq` | Stabilité sous perturbation des prix et de `φ` (`n_equiv_stability`) |
| Crowd | Brier et log-loss contre le marché, bootstrap par blocs, walk-forward, `β` contre 0 |
| Anti-fuite | Aucune donnée postérieure à `as_of` ; test automatisé |
| Biais de sélection | Inclure annulés, contestés, 50-50, amendés |

Un marché liquide est déjà un agrégateur performant : le produit le dit.

---

## 9. API (contrat v1)

| Méthode | Route | Description | Accès |
|---|---|---|---|
| `POST` | `/v1/risk-reports` | Portefeuille importé, hypothétique, ou adresse **dans le corps** | Quota ; SIWE si wallet |
| `GET` | `/v1/risk-reports/{id}` | Résultat avec hypothèses et statuts | Propriétaire |
| `POST` | `/v1/scenarios` | Scénario déclaré sur un portefeuille | Quota |
| `GET` | `/v1/markets/{id}/rules` | Versions des règles | Selon licence |
| `GET` | `/v1/markets/{id}/ambiguity` | Signalements, citations, statut de revue | Selon licence |
| `GET` | `/v1/markets/{id}/liquidity?size=` | VWAP, slippage, profondeur | Selon licence |
| `GET` | `/v1/audit/{score_id}` | Chaîne de reproductibilité | **Mêmes droits que le résultat** |

Recherche (non exposé avant passage en produit) : soumission de prévisions, consensus, scores.

Toute réponse contient `as_of`, `horizon`, `formula_version`, `score_id`, `data_quality`, `staleness` et les statuts applicables. Aucune route d'ordre ni d'écriture on-chain. Les routes de données de marché ne sont publiques que si la licence autorise la redistribution.

---

## 10. Structure du repo

```
polyrisk/
├── polyrisk/
│   └── formulas/        # fonctions PURES : noyau, blocks, liquidity, returns, scoring, backtest, copula
├── tests/golden/        # 147 tests : référence, validations croisées, contrats d'entrée
├── tests/integration/   # 75 tests PostgreSQL 16 (cluster jetable)
├── adapters/
│   ├── user_import/     # CSV et saisie, première classe
│   └── polymarket/      # activé après G0
├── ingestion/
├── schema/              # schema_v0.6.sql + roles_v0.6.sql (migrations à écrire)
├── ai/                  # assainissement, parser de règles
├── review_console/
├── api/
├── web/
├── backtest/
├── research/            # crowd, dépendance, Kelly joint : isolé du produit
└── ci/
    ├── no_execution_check.py
    ├── dependency_allowlist.toml
    └── egress_policy.yaml     # (hôte, méthode, chemin, méthode JSON-RPC)
```

**Règle d'or :** `formulas/` n'a ni I/O, ni réseau, ni LLM. `research/` ne peut pas être importé par `api/` (test d'architecture).

---

## 11. Légal & conformité

| Sujet | Constat (9 décembre 2026) | Action |
|---|---|---|
| Données Polymarket | Restrictions §4.2 des CGU [S1] | G0 : accord écrit ou option B |
| Données Kalshi | Usage personnel ; ni dérivés, ni IA, ni stockage [S3][S4] | Exclu sans licence |
| UE | Options binaires : interdiction au détail ; distribution d'instruments financiers soumise à agrément [S5] | Qualifier le service ; exclure le détail UE jusqu'à avis |
| France | Plateformes jugées illégales, blocage ordonné [S6][S7] | Qualifier le risque de promotion |
| États-Unis | Divergence entre cours d'appel sur les contrats sportifs, recours pendant devant la Cour suprême, nouvelle règle CFTC de début décembre [S16] | Suivre ; ne rien présumer par État |
| Restrictions territoriales Polymarket | Liste évolutive, contournement par VPN interdit [S1] | Ne jamais aider à contourner |
| Conseil financier | Dépend des fonctionnalités réelles ; un disclaimer n'exempte pas | Avis avant M6, API payante, lancement |
| Données wallet | Potentiellement personnelles | Base légale, minimisation, durée, droits, AIPD si nécessaire |
| LLM | Aucune donnée wallet | DPA, région, rétention, droit d'envoyer le texte des règles |
| Sanctions | Pas de blocage générique sans avis | Procédure documentée si obligation |
| Marketing | Pas de promesse de performance ni de « diversification garantie » | Revue des textes |

> Ce document n'est pas un avis juridique. Les portes G0 à G2 doivent être validées par un conseil qualifié sur chaque marché visé.

---

## 12. KPIs & critères d'arrêt

**Produit :** utilisateurs cibles actifs par semaine (P1 : 5) ; rétention à 4 semaines ; latence p95 < 5 s pour ingestion et métriques déterministes à 50 positions (hors LP ES hors budget) ; part des portefeuilles entièrement couverts (positions lues, blocs identifiés).

**Qualité :** écarts de réconciliation non signalés = 0 ; contraintes confirmées violées au règlement ; couverture VaR à horizon ; citations valides = 100 % ; rappel M3 sur incidents ; scores déterministes recalculables **à tolérance documentée** (les sorties LLM sont conservées, pas recalculées).

**Arrêt ou pivot :**
1. G0 : ni licence ni option B viable → pas de produit commercial.
2. P1 : aucun utilisateur récurrent après entretiens et usage vérifié → pivot.
3. Recherche : `β` indiscernable de 0 au nombre de blocs requis → abandonner consensus et sizing.

---

## 13. Risques projet

| Risque | Prob. | Impact | Mitigation |
|---|---|---|---|
| Droits sur les données refusés ou trop chers | Élevée | Fatal | G0 avant tout ; option B |
| Qualification réglementaire (UE, FR) | Élevée | Fatal | Avis de cadrage en P0 |
| Marché payant trop petit, d'autant plus si le détail est exclu | Élevée | Fatal | Découverte en semaines 0–3 |
| Migration de protocole ou d'API | Élevée | Moyen | Adaptateurs versionnés, tests de contrat |
| Contrainte logique fausse (règles divergentes) | Moyenne | Élevé | Revue obligatoire, lien aux versions de règles, stress 50-50 |
| Intervalle d'ES trop large pour être utile | Moyenne | Moyen | Contraintes logiques, scénarios déclarés |
| Hallucination ou injection sur les règles | Moyenne | Élevé | §6.4 |
| Dérive vers le trading | Moyenne | Fatal | CI, allowlist, egress, revue |
| Sybil et collusion (recherche) | Moyenne | Élevé | Contributeurs vérifiés, marchés assignés |
| Concurrence non étudiée | Inconnue | Élevé | Étude concurrentielle en P0 |

---

## 14. Monétisation (hypothèses, conditionnées à G0 et G2)

| Offre | Contenu | Cible |
|---|---|---|
| Gratuit | Portefeuille saisi ou un wallet contrôlé ; issues, `N_eq`, liquidité | Preuve d'utilité |
| Pro | Horizon, scénarios, alertes, historique, exports | Là où le droit le permet |
| Desk | Moteur en environnement du client, avec ses propres données | Professionnels |

Aucun revenu d'affiliation. Le crowd privé n'est plus un argument de vente tant qu'il n'a pas franchi le §5.8.

---

## 15. Prochaines actions

1. Envoyer la demande écrite à Polymarket en décrivant exactement le service (lecture, calculs dérivés, clients visés).
2. Prendre un avis juridique de cadrage sur : qualification du service, clients de détail UE/France, option B.
3. Mener 5 à 10 entretiens avec un rapport « issues + perte maximale + intervalle d'ES » produit avec `polyrisk.formulas` sur des positions et prix fournis par les volontaires. Ne pas envoyer d'analyses non sollicitées.
4. Fixer équipe, budget et critère chiffré de G0.
5. Faire l'étude concurrentielle.
6. Intégrer `polyrisk/formulas` et `tests/golden/test_golden.py` en CI avec le contrôle d'egress, avant le premier connecteur.

---

## Annexe A — Audit de la v0.3 et corrections

Les valeurs numériques du §5.12 de la v0.3 sont arithmétiquement exactes ; les défauts sont dans les cas non testés, la faisabilité et le périmètre. Historique v0.1 → v0.3 : voir les annexes de la v0.3.

| # | Gravité | Problème v0.3 | Correction |
|---|---|---|---|
| A1 | Bloquant | Cible incluant des acteurs que les CGU Polymarket excluent sans accord écrit ; vérification renvoyée « avant monétisation » | G0, §0.1 |
| A2 | Bloquant | Kalshi intégré alors que ses conditions interdisent usage commercial, stockage et IA | Hors périmètre |
| A3 | Bloquant | Cadre UE/France non traité | §0.1, §11 |
| A4 | Bloquant | ENB discontinu : 1,00 pour cinq positions corrélées à 1e-6 | `N_eq`, §5.1 |
| A5 | Bloquant | Stress `δJ` réduisant le risque d'un portefeuille YES/NO | `s sᵀ`, §5.5 |
| A6 | Majeur | Crowd et sizing sur le chemin critique, avec 30 à 200 événements | Recherche, §5.8, §7 |
| A7 | Majeur | Risque joint dépendant de corrélations non identifiables | Tables exactes et intervalle d'ES, §5.2–5.3 |
| A8 | Majeur | Co-mouvance des prix estimée mais jamais utilisée ; horizon de VaR non défini | §5.4 |
| A9 | Majeur | Taille NO calculée au prix YES (+58 % sur l'exemple) | §5.9 |
| A10 | Majeur | Paiements supposés 0/1 ; combos absents | §3, §4, §5.2 |
| A11 | Majeur | Scores M3 bas auto-publiés ; une source absente peut rester verte | §6.4, plancher |
| A12 | Majeur | Implications codées par `ρ = 1`, incompatible avec une matrice générale | Blocs, §5.2 |
| A13 | Majeur | Poids `w_i` jamais définis | §5.7 |
| A14 | Majeur | Positions Kalshi supposées lisibles par wallet | Import ou rien, §1.2 |
| A15 | Majeur | Egress « GET seulement » incompatible avec RPC et LLM | §2.4 |
| A16 | Majeur | Audit public et stockage immuable exposant ou figeant des données personnelles | §2.4, §3 |
| A17 | Mineur | Sensibilité à la copule t sans effet à `p = 0,5` | Signalé, §5.5 |
| A18 | Mineur | Kupiec sur un risque à la résolution discret et non répété | §8 |
| A19 | Mineur | Révélation au quorum sans fermeture du lot | §6.3 |
| A20 | Mineur | Citations vérifiées sur le texte normalisé, offsets sur le texte brut | §2.4, M3 |
| A21 | Mineur | M6 « sans wallet » mais plafond de cluster sans saisie d'exposition | M6 |
| A22 | Mineur | Clipping à 0,01 pour des marchés cotés sous 1 % | §5.7 |
| A23 | Mineur | Blocs de code cassant le rendu (§5.5, §5.7) ; KPI « reproductibilité 100 % » contredisant §2.3 ; adresse dans l'URL ; risque orphelin « agents LLM » ; critères d'arrêt en double | Corrigés |

### Ce que cette révision n'a pas validé

- Aucun appel réel aux API des plateformes ; aucun backtest sur données de marché.
- Les conditions contractuelles et textes réglementaires sont résumés, non interprétés juridiquement.
- Les poids M3, plafonds de sizing et seuils produit restent des hypothèses.

---

## Annexe B — Correctifs v0.4 → v0.5 et statut de validation

| Lot | Correctif | Statut v0.5 |
|---|---|---|
| A1 | CDF bivariée : validation stricte de `ρ`, formules exactes aux frontières `−1, 0, +1`, traitement stable près de ±1 | Implémenté ; pour `abs(ρ) > 0,995`, coordonnées somme/différence et réflexion pour les corrélations négatives ; ailleurs quadrature GL vectorisée. L'erreur de 1,3 point annoncée pour `a=b=1, ρ=1` n'a pas été reproduite : le noyau v0.4 renvoyait déjà la valeur exacte dans ce cas. Le contrôle de domaine manquait. |
| A2 | Table exacte à `δ=1` | Implémenté en `O(n log n)` avec masses nulles retirées |
| A3 | Paiement fractionnaire et règle combo explicite | Implémenté ; `unknown`, faute de règle ou fraction non compatible échouent |
| A4 | Contrôle d'entrées horizon et diagnostics `a_i` | Implémenté ; seuil de matérialité laissé configurable et non calibré par défaut |
| A5 | Consensus, clipping, poids nuls | Implémenté ; somme des poids nulle revient au prix de marché |
| A6 | Issues binaires strictes, bootstrap par blocs et censure des IC | Implémenté ; le bootstrap est une option coûteuse de recherche |
| A7 | Validation d'indices non négatifs et d'arité | Implémenté |
| A8 | Contrôles de succès LP, alpha, finitude, limites de niveaux et budget temps | Implémenté avec statuts de résultat |
| B1–B2 | ES_min non additive ; validation sur la sévérité de queue | Corrigé dans les formules et le protocole de backtest |
| B3–B11 | Séparation marché/personnel, payloads rejouables, versions effectives, événements de règlement, lots, assignations, provenance et exposition commune | Schéma cible livré ; gardes d'exhaustivité `has_other`, de source par plateforme et d'ancrage de prix renforcées ; tests PostgreSQL et migration des données v0.4 restent à faire |
| C | Raccourci `ES_max` sans contraintes/combos, budget temps, projection Higham explicite | Raccourci et fonction Higham implémentés ; génération de colonnes au-delà de 16 marchés reste hors v0.5 |
| D1 | Risque commun plateforme/collatéral/suspension | Tables de données et sorties de scénario prévues ; pas de probabilité de défaillance inférée |
| D2 | Kelly joint | Spécifié comme recherche uniquement ; aucune taille conjointe livrée |
| D3–D4 | Réconciliation des marges et `N_eff_signal` | Implémentés par projection L1 et formule corrélationnelle |
| D5–D7 | Interprétation de `ρ`, gate BSS, plancher de puissance | Corrigé ; inflation de planification explicitement paramétrée |

**Validation exécutée dans l'environnement de revue :** tests déterministes Python : 44 réussis. Le module Hypothesis est optionnel ; son test de propriétés a été ignoré parce que la dépendance n'était pas installée dans cet environnement. Le SQL a fait l'objet d'une revue statique et de corrections de cohérence, mais n'a pas été exécuté contre un serveur PostgreSQL : il doit passer une installation propre et des tests de triggers/FK sur PostgreSQL 16 avant toute utilisation. Le DDL ne configure pas les rôles, RLS, stockage objet, KMS/HSM, Object Lock ni egress. Aucun endpoint, droit de données, backtest ou fait juridique n'a été re-vérifié dans le cadre de ce patch.

**Limitations persistantes :** `fit_rho` reste une estimation sous copule gaussienne ; les règlements fractionnaires sont exclus de ce modèle binaire ; le Kelly joint n'est pas implémenté ; la réparation PSD est une étape explicite qui doit être enregistrée ; le calcul ES reste plafonné par le budget et la cardinalité des états.

---

**Corrections de cette annexe par l'audit v0.6.** (1) Le correctif A2 est en **O(n²)**, pas O(n log n) (Annexe C, F-04). (2) « 44 tests réussis » n'était vérifiable par aucun fichier : l'archive v0.5 ne contenait aucun test ; v0.6 en livre 222. (3) Le SQL « non exécuté » a été appliqué sur PostgreSQL 16 sans erreur (41 tables) puis testé (75 tests) ; les gardes de la v0.5 se comportaient comme conçu, sauf les défauts de l'Annexe C.

---

## Annexe C — Audit de la v0.5 et correctifs v0.6

Méthode : chaque défaut est reproduit par un test qui **échoue sur le module ou le schéma v0.5 d'origine** et réussit sur v0.6.

| # | Gravité | Défaut v0.5 | Correctif v0.6 |
|---|---|---|---|
| F-01 | Majeur | `var_es` sans tolérance flottante : VaR décalée d'un atome (9 au lieu de 8) | `alpha − 1e-12`, test dédié |
| F-02 | Mineur | `platform_exposure` affichait des montants USD pour un snapshot `unavailable` | USD, gel et haircuts à `None` |
| F-03 | Mineur | Bootstrap de `fit_rho` n'interceptait pas `ArithmeticError` | Intercepté |
| F-04 | Mineur | Complexité de la table de stress annoncée O(n log n) | O(n²) documenté et mesuré |
| F-05 | Hygiène | Validateurs dupliquables entre modules | `_checks.py` partagé |
| F-s01 | Majeur | `TRUNCATE` contournait tous les triggers append-only/rétention (vérifié : `TRUNCATE private.forecast CASCADE` réussit) | Triggers `BEFORE TRUNCATE` sur 33 tables |
| F-s02 | Majeur | Filtre de paramètres : refusait `token_id` (public) mais laissait passer une adresse EVM ou un e-mail en valeur | Exemption `token_id`/`asset_id`, clés ajoutées, contrôle des valeurs |
| F-s03 | Majeur | `kind` / `evidence` d'une contrainte `confirmed` modifiables sans revue | Trigger d'immutabilité |
| F-s04 | Majeur | Combo mêlant plateformes ou sans jambe | Garde de plateforme + au moins 2 jambes au COMMIT |
| F-s05 | Mineur | Cote `bid > ask` étiquetée `ok` | CHECK (hors `crossed`) |
| F-s06 | Mineur | `bids`/`asks` non contrôlés | CHECK `jsonb_typeof = 'array'` |
| F-s07 | **Bloquant** | Supprimer un sujet effacé ayant un `forecaster` échouait (`SET NULL` après suppression du sujet) : l'effacement RGPD par destruction de clé était impossible | Garde corrigée |
| F-s08 | Majeur | Un score pouvait s'appuyer sur le règlement du token NO : issue inversée | Exige le token YES |
| F-s09 | Majeur | `p_market` pouvait venir d'une cote du token NO | Exige le token YES |
| F-s10 | Mineur | `supersedes` pouvait pointer vers n'importe quelle prévision | Même forecaster, même marché, autre lot, antérieure |

**Ajouts.** Module : `logical_blocks`, `portfolio_es_bounds`, `expected_loss_range`, liquidité, rendement, Brier/BSS, Kupiec/Christoffersen, simulateur de copule, stabilité de `N_eq`. SQL : `roles_v0.6.sql` (8 rôles NOLOGIN ; 8 fonctions de déclencheur en `SECURITY DEFINER` à `search_path` figé ; RLS sur 6 tables de données personnelles). Vérifié aussi avec un propriétaire non superutilisateur.

**Ce qui n'est PAS validé.**

- La RLS Crowd par paramètre de session protège des bugs applicatifs ; un service compromis peut fixer lui-même `polyrisk.subject_id`. Pour les rapports API, SEC-02 (0066) dérive le contexte de `session_user` (`private.api_db_principal`) : GUC ignoré, rôle de connexion = identité.
- Les fonctions `SECURITY DEFINER` doivent appartenir à un rôle non superutilisateur en production (contrôlé par test).
- **Décision ouverte :** aucune borne d'âge sur la cote `p_market` d'une prévision (une cote `ok` vieille de plusieurs jours est acceptée). Une borne trop courte bloque les contributeurs entre deux snapshots ; le choix est un arbitrage produit.
- Aucun appel réel aux API, aucun backtest sur données de marché, aucune migration des données v0.4, aucun test de restauration, de KMS/HSM ni d'egress.
- Faits externes : repris des consultations des 8–9 décembre 2026 ; non revérifiés le 10. Textes juridiques résumés, non interprétés.
- `ES_min` indisponible en pratique au-delà de ~13 marchés ; génération de colonnes non livrée. Kelly joint non livré.
- « Parfait » n'est pas atteignable : les paramètres de produit (seuils M3, plafonds de sizing, seuil de matérialité du recentrage) restent des hypothèses.

---

## Sources (consultées les 8 et 9 décembre 2026 ; non revérifiées le 10)

- [S1] Polymarket, Terms of Use (en vigueur au 11 août 2026) : https://polymarket.com/tos
- [S2] ICE, investissement dans Polymarket et distribution des données : https://ir.theice.com/press/news-details/2025/ICE-Announces-Strategic-Investment-in-Polymarket/default.aspx
- [S3] Kalshi, Data Terms of Use : https://kalshi-public-docs.s3.amazonaws.com/kalshi-data-terms-of-service.pdf
- [S4] Kalshi, Developer Agreement v1.1 : https://assets.kalshi.com/Kalshi-Developer-Agreement.pdf
- [S5] ESMA, 3 juillet 2026 : https://www.esma.europa.eu/press-news/esma-news/esma-reminds-firms-existing-rules-and-obligations-under-binary-option-measures
- [S6] ANJ, 24 février 2026 : https://anj.fr/plateformes-de-marches-de-prediction-des-sites-illegaux-en-france-qui-peuvent-presenter-des-risques
- [S7] ANJ, blocage de Polymarket : https://anj.fr/promotion-dune-offre-de-jeux-dargent-illegale-blocage-du-site-polymarket
- [S8] Kalshi API, portées des clés : https://docs.kalshi.com/api-reference/api-keys/create-api-key
- [S9] Polymarket, migration CLOB V2 : https://docs.polymarket.com/v2-migration
- [S10] Polymarket, changelog : https://docs.polymarket.com/changelog/predictions
- [S11] Polymarket, positions combos : https://docs.polymarket.com/api-reference/core/get-user-combo-positions
- [S12] Polymarket, frais : https://docs.polymarket.com/programs/fee-and-rebate-changes-november-2026
- [S13] Polymarket, wallets : https://docs.polymarket.com/trading/wallets-auth
- [S14] Polymarket, résolution : https://docs.polymarket.com/concepts/resolution
- [S15] Choueifaty, Froidure, Reynier, *Properties of the most diversified portfolio* : https://www.risk.net/journal-of-investment-strategies/2255764/properties-of-the-most-diversified-portfolio
- [S16] CoinDesk, 7 décembre 2026 : https://www.coindesk.com/policy/2026/12/07/too-early-for-supreme-court-intervention-kalshi-says-citing-cftc-rulemakings
- ERC-4361 : https://eips.ethereum.org/EIPS/eip-4361
