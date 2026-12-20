# POLYRISK v0.6.6 — kit de signature électronique des documents J-1 à J-8

Statut : **modèles à signer — aucune signature ni validation acquise.**

Ce kit permet de préparer et de faire signer les documents du dossier
`LEGAL_SIGNATURE_DOSSIER_v0.6.6.md` avec des outils libres et gratuits,
sans abonnement ni prestataire payant. Il ne remplace ni l'avis juridique, ni
la décision signée par les responsables désignés : tant qu'un document signé
n'est pas reçu, la ligne J-x correspondante reste `EN ATTENTE` et la décision
de production reste **NO-GO**.

## Contenu

- `J-1.pdf` à `J-8.pdf` : modèles PDF non signés, générés par
  `source/scripts/legal_templates.py`. Aucun champ (version, date, responsable,
  signature) n'est pré-rempli.
- Le circuit recommandé ci-dessous pour recueillir les signatures.

## Circuit recommandé — LibreSign auto-hébergé (0 €)

1. Héberger une instance Nextcloud locale ou interne (logiciel libre, sans
   frais de licence) et y installer l'application **LibreSign** (AGPL, gratuite,
   disponible sur l'App Store Nextcloud). Versions testées localement le
   18/12/2026 : Nextcloud 35.0.4, LibreSign 15.0.12.
2. Configurer l'autorité de certificat locale de LibreSign
   (`occ libresign:configure:openssl`) et installer les binaires de signature
   (`occ libresign:install --all`).
3. Téléverser les modèles `J-1.pdf` à `J-8.pdf` dans Nextcloud.
4. Pour chaque document, créer une demande de signature via l'interface ou
   l'API LibreSign (endpoint `POST /ocs/v2.php/apps/libresign/api/v1/request-signature`)
   avec le signataire prévu par le dossier :
   - J-1 : direction produit ;
   - J-2 : conseil juridique ;
   - J-3 : DPO + responsable de traitement (deux signatures) ;
   - J-4, J-5 : DPO ;
   - J-6 : responsable juridique/produit ;
   - J-7 : responsable juridique + DPO ;
   - J-8 : direction produit.
5. Le signataire signe avec le moyen d'identification activé par l'instance
   (compte, certificat local, code par e-mail). La signature produite est une
   **signature électronique simple ou avancée** au sens d'eIDAS, pas une
   signature électronique qualifiée (QES) : elle n'a pas automatiquement
   l'équivalence juridique d'une signature manuscrite dans l'Union européenne.
6. Télécharger les PDF signés (endpoint LibreSign `/apps/libresign/p/pdf/<uuid>`),
   puis intégrer chaque document avec `source/scripts/legal_intake.py`
   (vérifie version, date, responsable et signature avant d'écrire la ligne
   `REÇU` dans le dossier). Les lignes deviennent `REÇU — <fichier>` ; aucune
   porte G0/G1/G2 n'est validée automatiquement.

## Preuve locale réalisée (non probante)

Le 18/12/2026, le circuit a été vérifié localement de bout en bout :

- Nextcloud 35.0.4 + LibreSign 15.0.12 installés en conteneurs Docker locaux ;
- certificat local de signature généré, CRL externe désactivée pour le test ;
- modèle `J-1.pdf` téléversé, demande de signature créée, signature effectuée ;
- le PDF signé contient un champ de signature `/Sig` avec `/ByteRange` et
  l'objet de signature Adobe.

Cette preuve établit que le circuit fonctionne sur des logiciels libres et
gratuits. Elle ne constitue **pas** une signature des responsables désignés :
le PDF signé de test utilise un compte technique local `polyrisk` et n'inscrit
donc aucune validation juridique. Les documents J-1 à J-8 restent `EN ATTENTE`.

## Limites

- LibreSign auto-hébergé fournit des signatures électroniques simples/avancées.
  Pour une signature qualifiée eIDAS, un prestataire de confiance qualifié est
  requis ; ce point reste une décision juridique externe.
- La valeur juridique dépend de l'identification du signataire, de la politique
  de signature et des décisions des responsables : elle n'est pas établie par
  ce kit.
- Les preuves AWS réelles (KMS, S3 Object Lock, CloudTrail, RDS IAM) restent
  hors de ce kit et `EN ATTENTE` dans `QUALIFICATION_GATES_v0.6.6.md`.
