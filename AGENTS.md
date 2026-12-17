# Instructions de travail pour les agents

## Priorité : exécution, pas de narration

- Travailler directement dans le dépôt : explorer le code, modifier ou créer les fichiers nécessaires, lancer les vérifications disponibles et corriger les erreurs.
- Ne pas envoyer de messages intermédiaires annonçant une action, un plan, une prochaine étape ou une intention.
- Ne pas répéter le backlog, reformuler la demande, produire de longs comptes rendus ou justifier inutilement les décisions.
- Ne pas demander de confirmation pour les opérations techniques ordinaires et réversibles nécessaires à la tâche. Prendre les décisions cohérentes avec l'architecture et les conventions existantes.
- Avancer en parallèle sur les travaux indépendants. Ne pas bloquer un chantier qui ne dépend pas réellement d'une tâche en attente.
- Ne pas lancer de cycles de tests redondants : exécuter les contrôles pertinents, corriger les échecs et relancer les contrôles concernés.

## Compte rendu obligatoire — uniquement à la fin

Répondre seulement lorsque le travail demandé est terminé ou qu'un blocage concret empêche réellement de continuer.

Le compte rendu doit rester bref et contenir uniquement :
1. Résultat effectivement obtenu.
2. Fichiers créés ou modifiés.
3. Tests et vérifications réellement exécutés, avec leurs résultats.
4. Blocage concret éventuel.

Ne jamais présenter une action prévue comme une action réalisée. Ne jamais déclarer un test, une CI, une preuve externe ou une validation réussie sans résultat observable.

## Modifications GitHub

- Effectuer les changements dans la branche de travail appropriée.
- Créer des commits avec des messages explicites lorsque les changements sont prêts.
- Ne pas fusionner une PR, fermer une issue ou modifier une protection de branche sans autorisation explicite.
- Préserver les contrôles de sécurité et les critères de validation du projet. L'accélération signifie supprimer les attentes et répétitions inutiles, pas inventer des preuves ni masquer les risques.
