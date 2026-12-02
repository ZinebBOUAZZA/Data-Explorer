# Sécurité

## Signaler un problème

N’envoyez jamais une clé API ou des données personnelles dans une issue publique.

Pour signaler une vulnérabilité liée aux garde-fous, aux exports ou au traitement de données personnelles :

1. Contactez directement le propriétaire du dépôt.
2. Décrivez les étapes permettant de reproduire le problème.
3. Ne publiez pas de secrets, de réponses contenant des données personnelles ou des identifiants.

## Secrets

Le fichier `.env` doit rester local et est exclu du dépôt par `.gitignore`. Toute clé potentiellement exposée doit être révoquée puis remplacée.
