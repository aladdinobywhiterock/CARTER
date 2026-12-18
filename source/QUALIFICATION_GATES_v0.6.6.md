# POLYRISK v0.6.6 — dossier de qualification G0 / G1 / G2

Référence : issue #8, POLYRISK_SPEC_v0.6.md §0.1 et §13, ARCHITECTURE_VALIDATION_REPORT.md §10.

Ce dossier fixe pour chaque porte : critères mesurables, preuve attendue, artefact
et responsable. Une porte n'est franchie que lorsque TOUS ses critères ont une
preuve observable dans le dépôt ou sur l'infrastructure réelle. Une case sans
preuve reste `EN ATTENTE` — elle ne peut pas être déclarée validée.

Décision courante : **NO-GO production**. G0, G1 et G2 ne sont pas validées.

| Porte | Objet | Responsable | Décision |
|---|---|---|---|
| G0 | Droits sur les données et périmètre légal | Responsable juridique/produit | EN ATTENTE |
| G1 | Données personnelles et bêta fermée | Responsable juridique + DPO | EN ATTENTE |
| G2 | Offre publique et commerciale | Direction produit | EN ATTENTE |

## G0 — droits sur les données et périmètre

| # | Critère mesurable | Preuve attendue | Artefact | État |
|---|---|---|---|---|
| G0-1 | Option de données retenue : accord écrit d'une plateforme ou option B (import utilisateur seul) | document signé ou déclaration produit datée | dossier juridique | EN ATTENTE |
| G0-2 | Pays cibles et exclusions listés | liste signée | dossier juridique | EN ATTENTE |
| G0-3 | Collecte live non activée tant que G0 n'est pas levée | politiques d'egress déclaratives, adaptateurs non armés par défaut, avertissement G0 dans l'UI | `ci/egress_policy.yaml`, `ingestion/sources.py`, `web/components/Chrome.tsx`, `web/app/status/page.tsx` | **TENU techniquement** (aucun accès réseau réel n'a été exécuté) |
| G0-4 | Aucune route d'ordre, signature, dépôt/retrait ou transfert | `ci/no_execution_check.py` + `tests/architecture/test_boundaries.py` | rapport 9/10 de `validate.sh` | **TENU techniquement** |
| G0-5 | Egress deny-by-default | `ci/egress_policy.yaml` + `tests/architecture/test_boundaries.py::test_egress_policy_file_is_present_and_restrictive` | CI verte | **TENU techniquement** |
| G0-6 | Décision signée GO/NO-GO G0 | signature datée nommée | dossier juridique | EN ATTENTE |

## G1 — données personnelles et bêta

| # | Critère mesurable | Preuve attendue | Artefact | État |
|---|---|---|---|---|
| G1-1 | Base légale, consentement et finalité documentés | décision DPO | dossier RGPD | EN ATTENTE |
| G1-2 | Effacement d'un sujet : purge en cascade + non-résurrection après restauration | `tests/integration/test_backup_restore.py`, `test_migration_0063.py` | tests PG16 | **TENU techniquement** |
| G1-3 | Refus d'accès après effacement, clé détruite ou rétention échue | `test_0063_subject_authorization_requires_active_context_retention_and_live_key`, `test_revoked_principal_or_expired_retention_is_refused` | tests PG16 | **TENU techniquement** |
| G1-4 | Destruction cryptographique réelle des clés (KMS/HSM) | preuve d'appel KMS réel + politique de destruction | dossier AWS | EN ATTENTE |
| G1-5 | WORM : preuve non modifiable avant échéance | `tests/integration/test_worm_object_lock.py` (0067) | tests PG16 | **TENU techniquement** |
| G1-6 | Dépôt S3 Object Lock COMPLIANCE réel (versioning + rétention) | configuration du bucket + preuve de refus de suppression d'objet | dossier AWS | EN ATTENTE |
| G1-7 | DPIA / DPA et information des utilisateurs | documents signés | dossier RGPD | EN ATTENTE |
| G1-8 | Décision signée GO/NO-GO G1 | signature datée nommée | dossier juridique | EN ATTENTE |

## G2 — offre publique et commerciale

| # | Critère mesurable | Preuve attendue | Artefact | État |
|---|---|---|---|---|
| G2-1 | Qualification juridique produit et juridiction | avis écrit | dossier juridique | EN ATTENTE |
| G2-2 | CGU, avertissement et absence de conseil personnalisé | CGU signées + M6 désactivé | dossier juridique, UI | EN ATTENTE |
| G2-3 | Authentification production : JWT PS256 via AWS KMS, jamais le secret HS256 de développement | `tests/api/test_kms_auth.py`, anneau `kid` injecté en production | CI verte | **TENU techniquement** |
| G2-4 | Identité DB/API non forgeable (`session_user`, RLS) | `test_api_report_store.py`, `test_persistence_adr_contract.py` (0066) | CI verte | **TENU techniquement** |
| G2-5 | RDS IAM Auth réel et rôle de connexion par identité | preuve d'authentification IAM, `rds_iam` accordé, principal enregistré | dossier AWS | EN ATTENTE |
| G2-6 | RLS Crowd : le GUC `polyrisk.subject_id` reste forgeable par un service compromis | test adversarial + plan d'isolation | backlog SEC-02 (partiel Crowd) | **SAVOIR NOMMÉ — hors persistance API** |
| G2-7 | Rotation KMS opérationnelle et audit CloudTrail | preuve réelle de rotation + export CloudTrail | dossier AWS | EN ATTENTE |
| G2-8 | Décision signée GO/NO-GO G2 | signature datée nommée | dossier juridique | EN ATTENTE |

## Critères de sortie techniques de l'issue #8

| # | Critère | Preuve | État |
|---|---|---|---|
| 1 | Aucun P1 ouvert en SEC-02 | migration 0066, tests adversariaux | **TENU** (reste la preuve RDS IAM réelle) |
| 2 | Migrations rejouables + rollback/recovery documentés | 0064→0067 rejouées sur cluster neuf ; `MIGRATION_GUIDE_v0.6.5.md` | **TENU** pour les migrations DDL |
| 3 | CI PostgreSQL stricte verte, Python 3.12 et 3.13 | jobs CI | **TENU** (à reconfirmer après chaque push) |
| 4 | Tests adversariaux et de restauration verts | `tests/integration`, `test_backup_restore.py` | **TENU** |
| 5 | Runbook validé | procédure de restauration/recovery | EN ATTENTE |
| 6 | DB-06 : preuve AWS KMS, rotation, révocation, restauration | dossier AWS | EN ATTENTE |
| 7 | DB-05 : preuve S3 Object Lock réelle | dossier AWS | EN ATTENTE |
| 8 | G0/G1/G2 : décisions signées | dossier juridique | EN ATTENTE |

## Validation locale par émulation (non probante pour AWS)

`LOCAL_EMULATION_EVIDENCE_v0.6.6.md` consigne une validation locale exécutée
avec Floci (émulateur AWS gratuit) et PostgreSQL 16 local : anneau KMS PS256
(émission, rotation par `kid`, révocation), S3 Object Lock COMPLIANCE
(versioning, dépôt verrouillé, refus de suppression, limite de l'émulation sur
la reconfiguration de rétention par défaut), CloudTrail local, collecteur
`scripts/aws_evidence.py` (13/13 contrôles sur l'émulateur) et chaîne WORM de
bout en bout (S3 verrouillé + `private.worm_entry`).

Cette validation **ne lève aucune ligne `EN ATTENTE`** : elle prouve le
comportement logiciel face à une API AWS-compatible, pas l'état d'un compte
AWS réel. Les preuves AWS (KMS, RDS IAM, S3 Object Lock, CloudTrail) restent à
produire selon la procédure `AWS_ACCESS_REQUEST_v0.6.6.md`.

## Collecte des preuves AWS (outil fourni)

`scripts/aws_evidence.py` interroge KMS, S3, CloudTrail, STS et, si `--rds-dsn`
est fourni, l'identité PostgreSQL (`session_user`, appartenance `rds_iam`,
présence dans `private.api_db_principal`). Il n'écrit qu'un rapport JSON sans
matériel de clé et n'accepte aucune preuve s'il n'y a pas d'identifiants AWS.

```bash
python scripts/aws_evidence.py --region eu-west-1 \
  --kms-key v1=arn:aws:kms:eu-west-1:<compte>:key/<id> \
  --bucket polyrisk-worm-audit \
  --rds-dsn 'host=<rds> dbname=<db> user=<role>' \
  --probe-delete --output aws_evidence.json
```

Contrôles bloquants : clé KMS activée `SIGN_VERIFY` RSA, clé publique lisible,
CloudTrail actif dans la région, bucket avec versioning `Enabled`, Object Lock
`Enabled`, rétention par défaut `COMPLIANCE`, sonde de suppression refusée,
`rds_iam` présent et membre, rôle enregistré dans `private.api_db_principal`.
Sortie 2 sans identifiants : aucune preuve n'est produite, ce qui est l'état
actuel faute d'accès AWS dans la session.

## Exploitation : point d'entrée de déploiement

`scripts/serve_api.py` construit l'anneau KMS depuis l'environnement et
l'injecte dans l'API (`--factory` pour uvicorn). Sans `POLYRISK_KMS_KEY_RING` en
production, le démarrage est refusé ; le secret HS256 de développement n'est
jamais un repli. Un jeton PS256 émis par KMS est accepté, un jeton HS256 est
refusé (testé).

## Dossier de signatures juridiques et DPO

Les documents à signer (décision GO, avis juridique, DPA, DPIA/AIPD, validation
DPO, décisions G0/G1/G2) sont dans `LEGAL_SIGNATURE_DOSSIER_v0.6.6.md`. Aucune
ligne de ce dossier n'est validée : toutes restent `EN ATTENTE` jusqu'à réception
d'un document portant version, date, responsable et signature.

Le kit `LEGAL_SIGNING_KIT_v0.6.6/` fournit les modèles PDF non signés
(`J-1.pdf` à `J-8.pdf`) et le circuit de signature électronique auto-hébergé
(Nextcloud + LibreSign, sans frais de licence). Ce circuit produit des
signatures électroniques simples ou avancées, pas qualifiées eIDAS ; l'intégration
d'un document signé passe par `scripts/legal_intake.py`. Le kit ne modifie
aucun état du dossier : les lignes restent `EN ATTENTE` tant qu'un responsable
désigné n'a pas signé.

## Règle de contribution

Chaque ligne `EN ATTENTE` doit être close par une preuve ajoutée au dossier, jamais
par une déclaration. Le passage de la décision globale à GO exige :
aucun `EN ATTENTE` sur les portes G0/G1/G2, CI verte sur `main`, et preuves AWS
KMS / RDS IAM / S3 Object Lock / CloudTrail datées et attribuées.
