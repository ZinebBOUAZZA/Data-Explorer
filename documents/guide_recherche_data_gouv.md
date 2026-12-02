# Guide de recherche sur data.gouv.fr — Cellule Data Santé de Valmont (document fictif)

## Bien choisir ses mots-clés
Le moteur de recherche de data.gouv.fr combine les mots avec un ET logique : chaque mot ajouté réduit le nombre de résultats. Il faut donc utiliser un ou deux mots courts et précis, par exemple « pharmacies », « vaccination grippe » ou « urgences ». Les mots génériques comme « données », « fichier » ou « liste » donnent souvent zéro résultat et doivent être évités. Quand la question porte sur un territoire, on ajoute son nom au mot-clé (« pharmacies Île-de-France ») : les jeux de données régionaux remontent alors en premier. Si une recherche ne donne rien, on la relance avec un synonyme (« officines » au lieu de « pharmacies ») plutôt qu'avec plus de mots.

## Jeux de données et ressources
Un jeu de données (dataset) est une fiche qui décrit un sujet : titre, organisation productrice, licence, date de mise à jour. Il contient une ou plusieurs ressources, c'est-à-dire des fichiers (CSV, XLSX, JSON, ZIP...). Chaque jeu de données et chaque ressource possède un identifiant unique. Pour analyser des chiffres, il faut choisir une ressource au format CSV ou XLSX.

## Choisir le bon jeu de données
Entre plusieurs résultats, on privilégie le jeu de données publié par une organisation officielle (ministère, agence régionale de santé, région, INSEE), le plus récent, et dont la couverture géographique correspond à la question. Un jeu de données régional ne permet pas de répondre à une question nationale. Il faut toujours vérifier la date de mise à jour avant d'utiliser un chiffre.

## Lire un fichier sans le télécharger
L'API Tabular de data.gouv.fr permet de lire un fichier CSV ou XLSX sans le télécharger. Elle donne la liste des colonnes, leur type, le nombre total de lignes, et quelques lignes d'exemple. Elle sait aussi calculer des agrégats côté serveur : regrouper par une colonne (par exemple le département) et compter les lignes, ou calculer une somme, une moyenne, un minimum ou un maximum. C'est beaucoup plus rapide et économe que de lire toutes les lignes.

## Licences et citation
La plupart des données de data.gouv.fr sont sous Licence Ouverte (Etalab) : elles peuvent être réutilisées librement à condition de citer la source et la date de dernière mise à jour. Toute réponse de la cellule cite donc le titre du jeu de données, l'organisation productrice et le lien vers sa page sur data.gouv.fr.
