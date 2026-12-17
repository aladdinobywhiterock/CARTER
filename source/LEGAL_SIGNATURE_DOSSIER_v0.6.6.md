# POLYRISK v0.6.6 — dossier de signatures juridiques et DPO

Statut du dossier : **À SIGNER — aucune validation acquise**.
Ce document fournit les modèles à compléter et signer. Une ligne sans version,
date, responsable et signature datée reste `EN ATTENTE` ; elle ne peut pas être
considérée comme validée. Les signatures ne sont jamais présumées.

Référence : issue #8, `QUALIFICATION_GATES_v0.6.6.md`, POLYRISK_SPEC_v0.6.md §0.1/§13.

## Tableau de suivi des signatures

| # | Document | Version | Date | Responsable | Signature / approbation | État |
|---|---|---|---|---|---|---|
| J-1 | Décision formelle GO ou réserves motivées | — | — | Direction produit | — | EN ATTENTE |
| J-2 | Avis juridique signé | — | — | Conseil juridique | — | EN ATTENTE |
| J-3 | DPA (accord de traitement des données) | — | — | DPO + responsable de traitement | — | EN ATTENTE |
| J-4 | DPIA / AIPD | — | — | DPO | — | EN ATTENTE |
| J-5 | Validation formelle du DPO | — | — | DPO | — | EN ATTENTE |
| J-6 | Décision G0 (données / périmètre) | — | — | Responsable juridique/produit | — | EN ATTENTE |
| J-7 | Décision G1 (données personnelles / bêta) | — | — | Responsable juridique + DPO | — | EN ATTENTE |
| J-8 | Décision G2 (offre publique / commerciale) | — | — | Direction produit | — | EN ATTENTE |

## J-1 — Décision formelle (GO ou réserves motivées)

- Version : ______
- Date : ______
- Responsable (nom, fonction) : ______
- Décision : ☐ GO  ☐ NO-GO  ☐ GO avec réserves (lister) : ______
- Réserves motivées : ______
- Signature : ______

## J-2 — Avis juridique

- Version : ______
- Date : ______
- Auteur (cabinet, nom, fonction) : ______
- Marchés / juridictions couverts : ______
- Qualification du service et restrictions : ______
- Conclusion (GO / NO-GO / limites) : ______
- Signature : ______

## J-3 — DPA (accord de traitement des données)

- Version : ______
- Date : ______
- Responsable de traitement : ______
- Sous-traitants / hébergeur (AWS : région, KMS, S3) : ______
- Catégories de données et finalité : ______
- Durée, rétention, sort des données en fin de contrat : ______
- Transferts hors UE et garanties : ______
- Signatures (deux parties) : ______

## J-4 — DPIA / AIPD

- Version : ______
- Date : ______
- Responsable : ______
- Nécessité de l'AIPD (motif) : ______
- Risques identifiés et mesures (minimisation, WORM, KMS, effacement) : ______
- Risques résiduels acceptés et par qui : ______
- Conclusion : ______
- Signature : ______

## J-5 — Validation formelle du DPO

- Version : ______
- Date : ______
- DPO (nom) : ______
- Périmètre validé : ☐ base légale  ☐ minimisation  ☐ rétention  ☐ effacement
  ☐ DPA  ☐ DPIA  ☐ information des utilisateurs
- Réserves : ______
- Signature : ______

## J-6 — Décision G0 (données / périmètre)

Critères concernés : G0-1, G0-2, G0-6 (`QUALIFICATION_GATES_v0.6.6.md`).

- Option retenue : ☐ accord écrit plateforme  ☐ option B (import utilisateur seul)
- Pays cibles et exclusions : ______
- Version : ______ Date : ______ Responsable : ______
- Décision : ☐ GO  ☐ NO-GO  ☐ réserves : ______
- Signature : ______

## J-7 — Décision G1 (données personnelles / bêta)

Critères concernés : G1-1, G1-4, G1-6, G1-7, G1-8 (`QUALIFICATION_GATES_v0.6.6.md`).

- Base légale et finalité : ______
- Rétention / effacement retenus : ______
- DPA/AIPD référencés (J-3, J-4) : ______
- Version : ______ Date : ______ Responsable : ______
- Décision : ☐ GO  ☐ NO-GO  ☐ réserves : ______
- Signature : ______

## J-8 — Décision G2 (offre publique / commerciale)

Critères concernés : G2-1, G2-2, G2-8 (`QUALIFICATION_GATES_v0.6.6.md`).

- Qualification juridique et juridiction : ______
- CGU et avertissements (aucun conseil personnalisé, M6 désactivé) : ______
- Version : ______ Date : ______ Responsable : ______
- Décision : ☐ GO  ☐ NO-GO  ☐ réserves : ______
- Signature : ______

## Règle de recevabilité

Un document ne devient une preuve que s'il porte : version, date, responsable
identifié et signature ou approbation formelle. Une signature ne peut être
remplacée par une déclaration dans un commit ou une conversation. À réception,
les lignes correspondantes de `QUALIFICATION_GATES_v0.6.6.md` seront mises à
jour avec la référence du document signé et la décision restera NO-GO tant que
toutes les lignes ne sont pas closes.
