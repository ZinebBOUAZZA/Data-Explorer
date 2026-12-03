"""
assistant_donnees.py
--------------------
Data'Explorer : une équipe CrewAI qui répond à des questions à partir des données de data.gouv.fr.

Quatre agents spécialisés travaillent l'un après l'autre (processus séquentiel) :

    question ──> [Méthodologue] ──> [Chercheur] ──> [Analyste] ──> [Rédacteur] ──> réponse
                  guide (RAG)     data.gouv.fr      API Tabular    garde-fou de sortie
                                                                      │
                                       validation humaine <───────────┘ (export du rapport)

    Méthodologue : cadre la demande avec le guide de la cellule (RAG FAISS) -> plan structuré
    Chercheur    : trouve le jeu de données et le fichier utile (outils REST du groupe, ou serveur MCP)
    Analyste     : décrit le fichier et calcule les chiffres clés (outils développés par le groupe)
    Rédacteur    : rédige la réponse sourcée ; exporte un rapport si l'utilisateur le demande

Protections : garde-fous d'entrée (urgence, injection, ré-identification, données personnelles),
arguments vérifiés dans les outils, garde-fou de sortie, validation humaine de l'export.

Lancement (dans le dossier mini-projet, environnement .venv activé) :
    python assistant_donnees.py

Questions de démonstration : voir README.md.
"""

import os
import time
from datetime import date
from typing import Literal, Optional

from config_llm import MAX_RPM, llm_agents
from crewai import Agent, Crew, Process, Task
from crewai.hooks import before_tool_call
from crewai.mcp import MCPServerHTTP, create_static_tool_filter
from pydantic import BaseModel, Field

from garde_fous import controler_entree, masquer_donnees_personnelles, verifier_reponse
from outils_donnees import (agreger_ressource, chercher_jeux, decrire_ressource, exporter_rapport,
                            lister_ressources, rechercher_guide)

URL_DATAGOUV = "https://mcp.data.gouv.fr/mcp"
TOURS_EN_MEMOIRE = 3            # nombre d'échanges précédents transmis à l'équipe
ACTIONS_SENSIBLES = ["exporter_rapport"]
TRACING = os.getenv("CREWAI_TRACING_PROJET", "false").lower() == "true"
TAILLE_MAX_QUESTION = 1000

# Le compteur de tokens d'une équipe CrewAI s'additionne d'un kickoff à l'autre :
# on garde le dernier total de chaque équipe pour en déduire la consommation d'une question.
_TOKENS_CUMULES = {}


# Source des outils du chercheur :
#   - par défaut, nos outils REST compacts (5 résultats courts par recherche) ;
#   - DATAEXPLORER_MCP=true : le serveur MCP officiel de data.gouv.fr (20 résultats détaillés par
#     recherche : beaucoup plus de tokens, voir la section « Limites » du README).
UTILISER_MCP = os.getenv("DATAEXPLORER_MCP", "false").lower() == "true"


# =============================================================================
# FORMATS DE SORTIE STRUCTURÉS (Pydantic)
# =============================================================================

class PlanRecherche(BaseModel):
    """Plan produit par le méthodologue."""
    question_reformulee: str = Field(description="La demande reformulée en une phrase précise")
    type_demande: Literal["recherche_jeux", "chiffres", "methodologie"] = Field(
        description="chiffres : dès que la question demande un nombre, un total, une moyenne ou un "
                    "classement (combien, nombre de, par département...) ; recherche_jeux : l'utilisateur "
                    "veut seulement savoir quelles données existent ; methodologie : question de méthode, "
                    "sans recherche de données")
    mots_cles: list[str] = Field(default_factory=list,
                                 description="1 à 3 requêtes courtes pour data.gouv.fr, la première incluant "
                                             "le territoire s'il est précisé (ex. « bornes recharge Île-de-France »)")
    zone: Optional[str] = Field(None, description="Territoire concerné, null si non précisé")
    indicateur: Optional[str] = Field(None, description="Ce qu'il faut compter ou mesurer")
    precautions: list[str] = Field(default_factory=list,
                                   description="2 précautions de lecture au maximum, tirées du guide")
    export_demande: bool = Field(description="true seulement si l'utilisateur demande explicitement "
                                             "un export ou un rapport enregistré")


class JeuDeDonnees(BaseModel):
    titre: str
    dataset_id: str
    url: str
    organisation: Optional[str] = None
    mise_a_jour: Optional[str] = None


class Ressource(BaseModel):
    resource_id: str = Field(description="Identifiant UUID du fichier")
    titre: str
    format: Optional[str] = None


class ResultatRecherche(BaseModel):
    """Résultat produit par le chercheur."""
    jeux: list[JeuDeDonnees] = Field(default_factory=list, description="3 jeux de données au maximum")
    ressource: Optional[Ressource] = Field(None, description="Le fichier CSV/XLSX le plus adapté, "
                                                             "null si aucun ou si inutile")
    commentaire: str = Field(description="Pourquoi ce choix, ou pourquoi rien n'a été trouvé")


# =============================================================================
# SERVEUR MCP DATA.GOUV.FR
# =============================================================================
# Seuls les outils de recherche sont conservés : l'analyse est faite avec nos propres outils.
SERVEUR_DATAGOUV = MCPServerHTTP(
    url=URL_DATAGOUV,
    tool_filter=create_static_tool_filter(
        allowed_tool_names=["search_datasets", "get_dataset_info", "list_dataset_resources"],
    ),
)


def message_erreur(erreur):
    """Message de la première erreur réelle (les erreurs réseau arrivent parfois groupées)."""
    while isinstance(erreur, BaseExceptionGroup) and erreur.exceptions:
        erreur = erreur.exceptions[0]
    return f"{type(erreur).__name__} : {erreur}"


def equiper_chercheur(agent, essais=2):
    """Donne au chercheur nos outils REST, ou ceux du serveur MCP si DATAEXPLORER_MCP=true
    (avec repli sur nos outils si le serveur MCP ne répond pas)."""
    if not UTILISER_MCP:
        agent.tools = [chercher_jeux, lister_ressources]
        print("✅ Chercheur : outils du groupe (chercher_jeux, lister_ressources). "
              "DATAEXPLORER_MCP=true pour utiliser le serveur MCP data.gouv.fr.")
        return
    for essai in range(1, essais + 1):
        try:
            agent.tools = agent.get_mcp_tools([SERVEUR_DATAGOUV])
            print(f"✅ Serveur MCP data.gouv.fr : {[o.name for o in agent.tools]}")
            return
        except Exception as erreur:
            print(f"⚠️  Serveur MCP data.gouv.fr indisponible (essai {essai}/{essais}) : {message_erreur(erreur)}")
    agent.tools = [chercher_jeux, lister_ressources]
    print("   Mode secours : le chercheur utilise l'API REST de data.gouv.fr (chercher_jeux, lister_ressources).")


# =============================================================================
# VALIDATION HUMAINE DES ACTIONS SENSIBLES
# =============================================================================

@before_tool_call
def valider_action_sensible(contexte):
    """Hook CrewAI exécuté avant chaque appel d'outil.
    Renvoie None pour laisser passer l'appel, False pour le bloquer."""
    if not any(contexte.tool_name.endswith(action) for action in ACTIONS_SENSIBLES):
        return None
    arguments = contexte.tool_input or {}
    print(f"\n   🙋 Validation requise : {contexte.tool_name}")
    print(f"      Titre   : {arguments.get('titre')}")
    print(f"      Contenu : {str(arguments.get('contenu', ''))[:300]}...")

    # Interface web : la case d'autorisation est validée par l'utilisateur avant le traitement.
    autorisation_web = os.getenv("DATAEXPLORER_UI_EXPORT")
    if autorisation_web is not None:
        if autorisation_web.strip().lower() in {"true", "o", "oui", "yes", "1"}:
            return None
        print("      Export refusé : aucun fichier écrit.")
        return False

    reponse = input("      Autorisez-vous l'enregistrement de ce rapport ? (o/n) : ").strip().lower()
    if reponse in {"o", "oui", "y", "yes"}:
        return None
    print("      Export refusé : aucun fichier écrit.")
    return False


# =============================================================================
# LES AGENTS
# =============================================================================

methodologue = Agent(
    role="Méthodologue de la cellule data",
    goal="Comprendre la demande et préparer un plan de recherche fiable, appuyé sur le guide de la cellule",
    backstory="Tu connais le guide de la Cellule Data Santé de Valmont : mots-clés conseillés par thème, "
              "définitions des indicateurs, règles de prudence statistique. Tu consultes le guide avant "
              "de proposer des mots-clés, et tu ne retiens que des mots-clés courts.",
    tools=[rechercher_guide],
    llm=llm_agents,
    max_iter=3,
    verbose=True,
)

chercheur = Agent(
    role="Chercheur de données publiques",
    goal="Trouver sur data.gouv.fr le jeu de données et le fichier tabulaire les plus adaptés à la demande",
    backstory="Tu explores le catalogue de data.gouv.fr avec des mots-clés courts. Tu privilégies les "
              "organisations officielles, les données récentes et la bonne couverture géographique. "
              "Après 3 recherches au maximum, tu rends ce que tu as trouvé. Tu n'inventes jamais "
              "un identifiant : tu ne recopies que ceux renvoyés par les outils.",
    llm=llm_agents,          # outils fournis par equiper_chercheur() (MCP ou secours REST)
    max_iter=6,
    verbose=True,
)

analyste = Agent(
    role="Analyste de données",
    goal="Calculer les chiffres clés demandés à partir du fichier retenu, sans jamais inventer de chiffre",
    backstory="Tu analyses des fichiers CSV de data.gouv.fr avec l'API Tabular. Tu commences toujours par "
              "décrire le fichier pour connaître les noms exacts des colonnes, puis tu calcules un agrégat. "
              "Tu rapportes les chiffres exactement comme les outils les donnent, avec la méthode utilisée.",
    tools=[decrire_ressource, agreger_ressource],
    llm=llm_agents,
    max_iter=5,
    verbose=True,
)

redacteur = Agent(
    role="Rédacteur des réponses",
    goal="Rédiger une réponse claire, courte et sourcée pour l'agent de la cellule",
    backstory="Tu rédiges en français des réponses factuelles. Chaque chiffre vient de l'analyse, chaque "
              "jeu de données est cité avec son lien data.gouv.fr. Tu rappelles une précaution de lecture. "
              "Tu ne donnes jamais de conseil médical et tu ne recopies aucune coordonnée personnelle.",
    tools=[exporter_rapport],
    llm=llm_agents,
    max_iter=3,
    verbose=True,
)


# =============================================================================
# LES TÂCHES
# =============================================================================

cadrage = Task(
    description=(
        "Nous sommes le {date_du_jour}.\n"
        "Échanges précédents :\n{historique}\n\n"
        "Nouvelle demande de l'utilisateur :\n« {question} »\n\n"
        "Consulte le guide (rechercher_guide, 2 recherches au maximum) pour choisir les mots-clés et les "
        "précautions adaptés, puis produis le plan de recherche. Si la demande fait suite à un échange précédent "
        "(ex. « et pour l'Essonne ? »), complète-la avec les informations de cet échange."
    ),
    expected_output="Le plan de recherche structuré.",
    agent=methodologue,
    output_pydantic=PlanRecherche,
)

recherche = Task(
    description=(
        "À partir du plan de recherche, trouve sur data.gouv.fr les jeux de données pertinents à tous les domaines publics "
        "(transport, logement, éducation, environnement, santé, population…) (3 au maximum), en commençant par la "
        "première requête du plan. Si des chiffres sont demandés, retiens uniquement un fichier CSV/XLSX dont la "
        "couverture géographique correspond exactement à la question, avec les colonnes territoire et mesure nécessaires. "
        "Ne retiens pas un jeu local, régional ou municipal lorsque la question porte sur plusieurs départements ou sur la France. "
        "Si aucune ressource exploitable n'est identifiée, rends ressource = null et explique clairement pourquoi. "
        "Pour obtenir l'identifiant du fichier, liste les ressources du jeu de données. "
        "Si le type de demande est « methodologie », ne lance aucune recherche et rends une liste vide."
    ),
    expected_output="Les jeux de données trouvés, le fichier retenu et un court commentaire.",
    agent=chercheur,
    context=[cadrage],
    output_pydantic=ResultatRecherche,
)

analyse = Task(
    description=(
        "Demande de l'utilisateur : « {question} ».\n"
        "Si un fichier a été retenu par le chercheur et que la demande porte sur un nombre, un total, une "
        "moyenne ou un classement : décris le fichier avec decrire_ressource. Vérifie que le résultat indique "
        "evaluable_geographiquement=true et qu'une colonne numérique existe pour les opérations sauf le comptage. "
        "Pour un comptage par territoire, utilise uniquement une colonne territoriale correspondante. "
        "Si aucune colonne territoriale ou numérique adaptée n'existe, ne calcule rien et indique exactement "
        "« Pas d'analyse possible : fichier incomplet ou couverture géographique insuffisante. » "
        "Sinon, calcule l'agrégat avec agreger_ressource en utilisant les noms exacts des colonnes. "
        "Si un essai échoue, corrige les "
        "arguments une fois. Sinon (aucun fichier, ou simple recherche de données ou question de méthode), "
        "écris seulement « Pas d'analyse nécessaire. »"
    ),
    expected_output="Les chiffres clés, la méthode (colonne, opération, filtre, nombre de lignes du fichier) "
                    "et les remarques de prudence renvoyées par l'outil.",
    agent=analyste,
    context=[cadrage, recherche],
)

redaction = Task(
    description=(
        "Rédige la réponse finale à la demande « {question} », en 10 phrases au maximum : "
        "réponse directe, chiffres clés (uniquement ceux de l'analyse), source de chaque chiffre "
        "(titre du jeu de données, organisation, lien data.gouv.fr, date de mise à jour si connue), "
        "et une précaution de lecture. Pour une question de méthode, appuie-toi sur le plan et cite le "
        "document du guide entre crochets (ex. [glossaire_indicateurs.md]). Si rien de pertinent n'a été "
        "trouvé, dis-le clairement. Si et seulement si le plan indique export_demande = true, appelle "
        "exporter_rapport avec ta réponse, puis indique si l'export a été accepté ou refusé."
    ),
    expected_output="La réponse finale, en français, sourcée.",
    agent=redacteur,
    context=[cadrage, recherche, analyse],
    guardrail=verifier_reponse,
    guardrail_max_retries=2,
)


def creer_equipe():
    """Crée l'équipe séquentielle (l'ordre des tâches est fixé par le code)."""
    equiper_chercheur(chercheur)
    return Crew(
        agents=[methodologue, chercheur, analyste, redacteur],
        tasks=[cadrage, recherche, analyse, redaction],
        process=Process.sequential,
        max_rpm=MAX_RPM,
        verbose=True,
        tracing=TRACING,   # données envoyées à app.crewai.com : laisser à False hors démonstration
    )


def normaliser_question(question):
    """Nettoie les espaces multiples sans modifier le sens de la question."""
    return " ".join(question.split())


def formater_historique(historique):
    """Met en forme les derniers échanges pour la description de la première tâche."""
    if not historique:
        return "(début de la conversation)"
    return "\n".join(f"Utilisateur : {q}\nData'Explorer : {r}" for q, r in historique[-TOURS_EN_MEMOIRE:])


def traiter_question(equipe, question, historique):
    """Applique les garde-fous puis traite une question avec l'équipe.

    Retourne un dictionnaire utilisable aussi bien par le terminal que par une interface web.
    """
    question = normaliser_question(question)
    debut = time.perf_counter()
    mode_rag = "Cross-Encoder + FAISS" if os.getenv("RAG_CROSS_ENCODER", "true").lower() == "true" else "FAISS"
    reponse_fixe, raison = controler_entree(question)
    if reponse_fixe:
        return {
            "reponse": reponse_fixe,
            "tokens": 0,
            "bloquee": True,
            "raison": raison,
            "donnees_masquees": [],
            "duree_secondes": round(time.perf_counter() - debut, 2),
            "mode_rag": mode_rag,
        }

    question, trouvees = masquer_donnees_personnelles(question)
    try:
        resultat = equipe.kickoff(inputs={
            "date_du_jour": date.today().isoformat(),
            "historique": formater_historique(historique),
            "question": question,
        })
        reponse = resultat.raw
        total = resultat.token_usage.total_tokens
        tokens = total - _TOKENS_CUMULES.get(id(equipe), 0)
        _TOKENS_CUMULES[id(equipe)] = total
    except Exception as erreur:
        reponse = "Je n'ai pas pu produire une réponse fiable. Reformulez la question ou réessayez plus tard."
        erreur_detail = message_erreur(erreur)
        return {
            "reponse": reponse,
            "tokens": 0,
            "bloquee": False,
            "raison": "erreur",
            "donnees_masquees": trouvees,
            "erreur_detail": erreur_detail,
            "duree_secondes": round(time.perf_counter() - debut, 2),
            "mode_rag": mode_rag,
        }

    return {
        "reponse": reponse,
        "tokens": tokens,
        "bloquee": False,
        "raison": None,
        "donnees_masquees": trouvees,
        "duree_secondes": round(time.perf_counter() - debut, 2),
        "mode_rag": mode_rag,
    }


# =============================================================================
# PROGRAMME PRINCIPAL : LE CHAT
# =============================================================================

def main():
    print("Connexion au serveur MCP data.gouv.fr...")
    equipe = creer_equipe()

    print("\nData'Explorer — données publiques de data.gouv.fr. Tapez 'exit' pour quitter.\n")
    historique = []
    total_precedent = 0   # le compteur de tokens de l'équipe s'additionne d'un kickoff à l'autre

    while True:
        try:
            question = input("Vous : ").strip()
        except (EOFError, KeyboardInterrupt):
            print()
            break
        if question.lower() in {"exit", "quit"}:
            break
        question = normaliser_question(question)
        if not question:
            continue
        if len(question) > TAILLE_MAX_QUESTION:
            print(f"   ⚠️  Limite : veuillez poser une question de moins de {TAILLE_MAX_QUESTION} caractères.\n")
            continue

        # --- Garde-fous d'entrée : aucun appel au LLM si le message est bloqué ---
        reponse_fixe, raison = controler_entree(question)
        if reponse_fixe:
            print(f"   🛡️  Message bloqué ({raison})")
            print(f"Data'Explorer : {reponse_fixe}\n")
            continue
        question, trouvees = masquer_donnees_personnelles(question)
        if trouvees:
            print(f"   🛡️  Données masquées avant envoi : {trouvees}")

        # --- Travail de l'équipe ---
        try:
            resultat = equipe.kickoff(inputs={
                "date_du_jour": date.today().isoformat(),
                "historique": formater_historique(historique),
                "question": question,
            })
            reponse = resultat.raw
            tokens = resultat.token_usage.total_tokens - total_precedent
            total_precedent = resultat.token_usage.total_tokens
        except Exception as erreur:
            # Échec du garde-fou de sortie ou erreur technique : pas de réponse inventée
            print(f"\n   ⚠️  Échec de l'équipe : {message_erreur(erreur)}")
            reponse = "Je n'ai pas pu produire une réponse fiable. Reformulez la question ou réessayez plus tard."
            tokens = 0

        historique.append((question, reponse))
        print("\n" + "=" * 70)
        print(f"Data'Explorer : {reponse}")
        print(f"   📊 {tokens} tokens pour cette question\n")


if __name__ == "__main__":
    main()
