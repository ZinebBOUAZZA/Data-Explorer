"""
indexer_documents.py
--------------------
Construit l'index FAISS du corpus de la cellule (dossier documents/ -> index_faiss/).

À relancer après chaque modification des documents. L'index est aussi construit
automatiquement à la première recherche, mais mieux vaut le préparer avant la démonstration :
l'API d'embedding peut être surchargée (erreur 503).

Lancement (dans le dossier mini-projet, environnement .venv activé) :
    python indexer_documents.py
"""

from rag import FICHIER_INDEX, construire_index, rechercher

index, morceaux = construire_index()
print(f"{len(morceaux)} morceaux indexés, vecteurs de {index.d} dimensions.")
print(f"Index sauvegardé : {FICHIER_INDEX}\n")

# Vérification rapide : une question par document
for question in ["Quels mots-clés utiliser pour chercher des pharmacies ?",
                 "Peut-on publier un chiffre calculé sur 5 établissements ?",
                 "Quelle différence entre un taux et un effectif ?"]:
    meilleur = rechercher(question, k=1)[0]
    print(f"{meilleur['score']:.3f} | {meilleur['source']} — {meilleur['section']}  <- {question}")
