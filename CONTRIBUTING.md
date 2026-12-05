# Contribuer à Data'Explorer

## Organisation recommandée

Chaque coéquipier utilise son propre compte GitHub et travaille sur une branche dédiée :

```bash
git switch -c fonctionnalite-ma-partie
git add <fichiers-modifies>
git commit -m "feat: description concise"
git push -u origin fonctionnalite-ma-partie
```

Puis créez une Pull Request vers `main` depuis GitHub.

## Avant une modification

```bash
git pull --rebase origin main
.venv/bin/python -m py_compile *.py
.venv/bin/python test_garde_fous.py
.venv/bin/python -m unittest -v test_suivi_conversation
```

## Attribution des commits

Configurez votre identité Git locale avant de contribuer :

```bash
git config user.name "Votre Nom"
git config user.email "l-email-associe-a-votre-compte-github"
```

Les commits réalisés avec cette identité permettent au professeur d’identifier les contributions de chaque membre.

## Règles

- Ne jamais envoyer `.env` ou une clé API.
- Tester les garde-fous avant une modification liée à la sécurité.
- Garder les réponses courtes, sourcées et prudentes.
- Documenter les nouvelles fonctionnalités dans `README.md`.
