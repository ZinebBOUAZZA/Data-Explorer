"""Historique et compteurs de l'interface Streamlit."""

from garde_fous import masquer_donnees_personnelles


def statut_reponse(resultat):
    if resultat["bloquee"]:
        return "bloquee"
    if resultat.get("raison") == "erreur":
        return "erreur"
    return "reussie"


def creer_echange(question, resultat):
    # On conserve la question masquée plutôt que sa version brute.
    question_masquee, _ = masquer_donnees_personnelles(question)
    return {"question": question_masquee, "resultat": dict(resultat)}


def historique_pour_equipe(echanges):
    """Seules les réponses abouties servent de contexte aux agents."""
    historique = []
    for echange in echanges:
        resultat = echange["resultat"]
        if statut_reponse(resultat) == "reussie":
            question = resultat.get("question_transmise", echange["question"])
            question, _ = masquer_donnees_personnelles(question)
            historique.append((question, resultat["reponse"]))
    return historique


def calculer_statistiques(echanges):
    stats = {"questions": len(echanges), "bloquees": 0, "erreurs": 0,
             "reussies": 0, "temps_moyen": None}
    duree = 0.0
    for echange in echanges:
        resultat = echange["resultat"]
        statut = statut_reponse(resultat)
        if statut == "bloquee":
            stats["bloquees"] += 1
        elif statut == "erreur":
            stats["erreurs"] += 1
        else:
            stats["reussies"] += 1
            duree += resultat.get("duree_secondes", 0)
    if stats["reussies"]:
        stats["temps_moyen"] = duree / stats["reussies"]
    return stats
