# POLYRISK v0.6.6 — validation locale par émulation AWS (Floci) et PostgreSQL 16

Statut : **preuve locale uniquement**. Ce document ne remplace aucune preuve AWS
réelle et ne lève aucune ligne `EN ATTENTE` du dossier G0/G1/G2
(`QUALIFICATION_GATES_v0.6.6.md`). La décision de production reste **NO-GO**.

## Environnement exécuté

| Élément | Valeur observée |
|---|---|
| Machine | Windows (`Microsoft Windows NT 10.0.26300.0`), même PC que le PostgreSQL 16 local |
| PostgreSQL | 16.4 portable, `V:\60_SYSTEM\PortableApps\PostgreSQL\16\bin` |
| Émulateur AWS | Floci 2.7.0 (`floci/floci:2.7.0`, Docker), port local 4566 |
| SDK | boto3 1.43.123 (machine d'audit uniquement, hors paquets applicatifs) |
| Coût | 0 € (aucun compte AWS, aucune ressource distante) |

L'émulateur a été démarré avec une région et un compte fictifs
(`eu-west-1`, compte `111122223333`). Les identifiants sont les valeurs de test
`test`/`test` attendues par l'émulateur ; aucune vraie clé n'a été utilisée ni
enregistrée.

## KMS local — anneau PS256 (DB-06)

Exécuté contre Floci :

1. Création d'une clé KMS `SIGN_VERIFY` / `RSA_2048` ; `DescribeKey` retourne
   `Enabled=true`, `KeyUsage=SIGN_VERIFY`, `KeySpec=RSA_2048`,
   `Origin=AWS_KMS`.
2. `KMSJWTKeyRing` construit sur cette clé : émission d'un jeton PS256 pour
   `user-1 / tenant-a / viewer`, vérification acceptée.
3. Rotation par anneau : ajout d'un kid `v2` (nouvelle clé RSA `SIGN_VERIFY`),
   émission avec `active_kid=v2`, vérification conjointe des jetons `v1` et
   `v2` pendant la fenêtre de recouvrement.
4. Révocation : anneau reconstruit sans `v1` -> le jeton `v1` est refusé
   (`AuthError`). Aucun repli HS256.

Limite : l'émulateur ne reproduit pas les politiques IAM/KMS réelles ni la
rotation automatique AWS (non supportée pour les clés asymétriques). Le coût
et l'audit CloudTrail réels ne sont pas simulés comme preuve.

## S3 Object Lock local — mode COMPLIANCE (DB-05)

Bucket local `polyrisk-worm-local` créé avec `ObjectLockEnabledForBucket=True` :

| Contrôle | Résultat observé |
|---|---|
| Versioning | `Enabled` |
| Object Lock | `Enabled` |
| Rétention par défaut | `COMPLIANCE`, 2555 jours |
| Dépôt verrouillé | `PutObject` rend un `VersionId` |
| Lecture de version | `HeadObject` retourne `ObjectLockMode=COMPLIANCE` et la date de rétention |
| Suppression de la version verrouillée | refusée : `AccessDenied` (« object protected by object lock ») ; l'objet reste lisible |
| Raccourcissement de rétention (`PutObjectRetention`) | refusé : `AccessDenied` |
| Suppression du bucket | refusée : `BucketNotEmpty` |
| Suppression sans `VersionId` | acceptée : ajout d'un marqueur de suppression (comportement S3 attendu), la version verrouillée reste présente |
| Modification de la rétention par défaut du bucket vers `GOVERNANCE` | **acceptée** par l'émulateur (limite de l'émulation : ce contrôle n'est pas bloquant dans Floci) ; configuration remise en `COMPLIANCE` ensuite |

## CloudTrail local

Sentier `polyrisk-local-audit` créé, `StartLogging` exécuté ;
`DescribeTrails` retourne le sentier, `GetTrailStatus` retourne
`IsLogging=true` et un `LatestDeliveryTime` ; `LookupEvents` retourne des
événements. Limite : les livraisons réelles vers S3, l'intégrité des journaux
et les événements de données ne sont pas une preuve CloudTrail AWS.

## Collecteur de preuves `scripts/aws_evidence.py` contre Floci

Après correction du nom d'opération S3 (voir PR séparée), exécution :

```
python scripts/aws_evidence.py --region eu-west-1 \
  --kms-key v1=arn:aws:kms:eu-west-1:111122223333:key/<id-local> \
  --bucket polyrisk-worm-local --probe-delete \
  --output local_aws_evidence.json
```

Résultat observé : **PASS, 13/13 contrôles OK** (rapport local
`local_aws_evidence.json`). Ce PASS porte sur l'émulateur : il n'est pas une
preuve AWS et ne change pas l'état des lignes `EN ATTENTE`.

## WORM de bout en bout : Floci S3 + PostgreSQL 16 local

Script ponctuel hors dépôt (non versionné) exécuté sur une base jetable
`polyrisk_e2e_local`, schéma v0.6 + rôles + migrations 0062–0067 :

1. Rapport API créé via `PostgresReportStore` et `create_app` (secret de test),
   identité liée à `session_user` (`api_e2e`) dans `private.api_db_principal`.
2. `publish_and_record` : `PutObject` COMPLIANCE dans Floci, puis
   `private.worm_entry` enregistrée via `PostgresWormStore` (rôle de service,
   RLS).
3. Chaîne vérifiée par `verify_worm_chain` : 1 entrée, `ok=true`, hash recalculé
   identique.
4. Suppression de la version S3 verrouillée refusée (`AccessDenied`).
5. Suppression de la ligne `private.worm_entry` refusée avant échéance
   (« WORM : suppression refusée avant l'échéance de rétention »).

La rétention WORM doit être au moins égale à celle du sujet
(`private.subject.retention_until`) : un premier essai avec 30 jours a été
refusé, ce qui confirme le contrôle ; l'essai retenu utilise 4 ans.

## Ce que cette validation ne prouve pas

- Aucune preuve AWS réelle : KMS, S3 Object Lock, CloudTrail, RDS IAM Auth et
  politiques IAM ne sont pas vérifiés sur un compte AWS.
- L'émulateur n'applique pas les politiques IAM (identités `test`/`test`
  privilégiées) et accepte des changements de configuration de rétention par
  défaut que la configuration AWS réelle doit être contrôlée séparément.
- Aucun test RDS IAM Auth réel (`rds_iam`, rôle de connexion) n'a été exécuté.
- Les critères G0/G1/G2 dépendant AWS restent `EN ATTENTE`.
- La signature électronique n'est pas validée ici : les documents J-1 à J-8
  restent `EN ATTENTE` jusqu'à réception de documents signés.
