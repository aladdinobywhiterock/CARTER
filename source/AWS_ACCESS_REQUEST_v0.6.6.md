# Accès AWS requis — collecte de preuves POLYRISK v0.6.6

Ce document décrit le périmètre minimal à accorder pour exécuter
`scripts/aws_evidence.py`. Aucune clé secrète ne doit être écrite ici ni dans Git.

## Identité

- Un rôle IAM assumable via AWS SSO ou un profil `~/.aws/config` autorisé.
- Profil : `--profile <nom>` ou variable `POLYRISK_EVIDENCE_PROFILE` (à confirmer).
- Principale recommandée : rôle de lecture d'audit, sans accès d'écriture hors sonde.

## Informations à fournir

| Élément | Exemple | Statut |
|---|---|---|
| Région AWS | `eu-west-1` | à confirmer |
| Bucket S3 de production | `polyrisk-worm-audit` | à confirmer |
| ARN(s) KMS (`kid=arn`) | `v1=arn:aws:kms:...` | à confirmer |
| Nom du sentier CloudTrail | `polyrisk-audit` | à confirmer |
| DSN RDS (optionnel) | `host=... dbname=... user=...` | à confirmer |

## Politique IAM

Le fichier `ci/aws_evidence_iam_policy.json` contient la politique minimale :

- lecture : `sts:GetCallerIdentity`, `kms:DescribeKey`, `kms:GetPublicKey`,
  `kms:GetKeyRotationStatus`, `s3:GetBucketVersioning`,
  `s3:GetBucketObjectLockConfiguration`, `s3:GetObjectRetention`,
  `s3:GetObjectVersion`, `cloudtrail:DescribeTrails`, `cloudtrail:GetTrailStatus` ;
- sonde `--probe-delete` : `s3:PutObject`, `s3:PutObjectRetention`,
  `s3:DeleteObjectVersion`, limités à `arn:aws:s3:::<bucket>/evidence/*` ;
  la suppression d'une version verrouillée COMPLIANCE doit être refusée par S3 ;
- signature de production : `kms:DescribeKey`, `kms:GetPublicKey`, `kms:Sign`
  sur la seule clé applicative.

Les trois emplacements `REPLACE_WITH_*` sont à remplacer par le compte, la
région, la clé et le bucket réels avant attachement.

## Lecture RDS

La sonde PostgreSQL vérifie `session_user`, la présence et l'appartenance au rôle
`rds_iam`, et l'enregistrement dans `private.api_db_principal`. Elle nécessite un
compte PostgreSQL authentifié par IAM Auth en lecture seule, sans accès aux
données des rapports.

## Ce que la collecte produit

Un fichier `aws_evidence.json` horodaté (UTC), contenant uniquement des
constats de configuration (aucun matériel de clé, aucun contenu d'objet). Sans
identifiants actifs, le script sort en code 2 et ne produit aucun rapport.

## Prérequis humains indépendants

- Décision GO signée.
- Avis juridique.
- DPA/DPIA et validation DPO.
