"""
outils_donnees.py
-----------------
Les outils développés par le groupe, au format CrewAI.

    rechercher_guide      : recherche documentaire (RAG FAISS) dans le guide de la cellule
    decrire_ressource     : colonnes, types, nombre de lignes et exemples d'un fichier CSV/XLSX
    agreger_ressource     : agrégat calculé côté serveur (compte, somme, moyenne, min, max)
    chercher_jeux         : recherche de jeux de données (API REST, 5 résultats compacts)
    lister_ressources     : fichiers d'un jeu de données (API REST)
    exporter_rapport      : enregistre un rapport dans exports/  -> ACTION SENSIBLE (validation humaine)

Les deux outils d'analyse s'appuient sur l'API Tabular de data.gouv.fr, qui lit les fichiers
sans les télécharger et calcule les agrégats côté serveur : un seul appel suffit pour compter
4 000 lignes par département, sans faire transiter les données dans le prompt.

Chaque outil a deux couches :
    - une fonction Python simple (testable sans LLM, voir test_garde_fous.py) ;
    - un outil @tool qui l'expose aux agents et renvoie du texte JSON.

Ce fichier n'est pas lancé directement : il est importé par les autres scripts du dossier.
"""

import json
import re
import time
import unicodedata
from datetime import datetime
from pathlib import Path
from urllib.parse import quote

import requests
from crewai.tools import tool

from garde_fous import masquer_donnees_personnelles
from rag import rechercher

# --- Configuration ---------------------------------------------------------
API_CATALOGUE = "https://www.data.gouv.fr/api/1"
API_TABULAR = "https://tabular-api.data.gouv.fr/api/resources"
DELAI = 30                       # secondes avant d'abandonner un appel HTTP
CODES_A_RETENTER = {429, 502, 503, 504}   # surcharge passagère : un nouvel essai suffit souvent
DUREE_CACHE = 600                # secondes pendant lesquelles une réponse réussie est réutilisée
TAILLE_MAX_CACHE = 200           # nombre maximum de réponses gardées en mémoire
MAX_GROUPES = 15                 # nombre maximum de groupes renvoyés au modèle
SEUIL_PETIT_EFFECTIF = 11        # règle de prudence du guide (regles_prudence_statistique.md)
DOSSIER_EXPORTS = Path(__file__).parent / "exports"

# Opérations proposées au modèle (en français) -> suffixe de l'API Tabular
OPERATIONS = {"compte": "count", "somme": "sum", "moyenne": "avg", "min": "min", "max": "max"}

# Identifiants attendus : on refuse tout le reste avant d'appeler l'API (garde-fou d'entrée d'outil)
RE_ID_RESSOURCE = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")
RE_ID_JEU = re.compile(r"^[0-9a-f]{24}$")
RE_COLONNE = re.compile(r"^[\w\- .']{1,80}$")

# Colonnes dont les valeurs ne sont jamais montrées au modèle dans les exemples
RE_COLONNE_SENSIBLE = re.compile(r"tel|phone|fax|telecopie|mail|courriel|nom_?usage|prenom", re.I)
RE_COLONNE_TERRITOIRE = re.compile(
    r"departement|département|region|région|commune|code_?(dep|com|geo)|territoire|ville|zone|academie|académie",
    re.I,
)
RE_TYPE_NUMERIQUE = re.compile(r"int|float|decimal|number|double", re.I)


def en_texte(resultat):
    """Convertit un résultat (dictionnaire ou liste) en texte JSON lisible par le modèle."""
    return json.dumps(resultat, ensure_ascii=False)


# Cache en mémoire des réponses réussies : {url: (instant, json)}.
# Les agents redemandent souvent la même recherche ou la même description de fichier
# au cours d'une question : on évite de refaire l'appel HTTP pendant DUREE_CACHE secondes.
_CACHE = {}


def vider_cache():
    """Vide le cache des appels HTTP (utile pour les tests)."""
    _CACHE.clear()


def _appeler(url, essais=2, pause=2):
    """GET avec cache : renvoie une réponse récente déjà obtenue, sinon interroge l'API."""
    en_cache = _CACHE.get(url)
    if en_cache and time.monotonic() - en_cache[0] < DUREE_CACHE:
        return en_cache[1]
    resultat = _appeler_api(url, essais, pause)
    est_une_erreur = isinstance(resultat, dict) and "erreur" in resultat
    if not est_une_erreur:                  # on ne garde jamais une erreur en cache
        if len(_CACHE) >= TAILLE_MAX_CACHE:
            _CACHE.pop(next(iter(_CACHE)))      # on retire la réponse la plus ancienne
        _CACHE[url] = (time.monotonic(), resultat)
    return resultat


def _appeler_api(url, essais=2, pause=2):
    """GET sur une API data.gouv.fr. Renvoie le JSON, ou {"erreur": ...} sans lever d'exception.

    Une surcharge passagère (429, 502, 503, 504) ou une coupure réseau est retentée une fois
    après une courte pause ; une réponse qui n'est pas du JSON est signalée proprement.
    """
    for essai in range(1, essais + 1):
        try:
            reponse = requests.get(url, timeout=DELAI)
        except requests.RequestException as erreur:
            if essai < essais:
                time.sleep(pause)
                continue
            return {"erreur": f"API data.gouv.fr injoignable ({type(erreur).__name__})."}
        if reponse.status_code in CODES_A_RETENTER and essai < essais:
            time.sleep(pause)
            continue
        if reponse.status_code != 200:
            return {"erreur": f"Erreur {reponse.status_code} de l'API data.gouv.fr : {reponse.text[:200]}"}
        try:
            return reponse.json()
        except ValueError:
            return {"erreur": "Réponse inattendue de l'API data.gouv.fr (pas au format JSON)."}


# =============================================================================
# FONCTIONS PYTHON (sans LLM)
# =============================================================================

def decrire(resource_id):
    """Colonnes, types, nombre de lignes et 3 lignes d'exemple d'une ressource tabulaire."""
    if not RE_ID_RESSOURCE.match(resource_id or ""):
        return {"erreur": f"Identifiant de ressource invalide : '{resource_id}' (format UUID attendu)."}

    profil = _appeler(f"{API_TABULAR}/{resource_id}/profile/")
    if "erreur" in profil:
        return {"erreur": "Cette ressource n'est pas lisible par l'API Tabular "
                          "(fichier non CSV/XLSX, ou pas encore analysé). Choisissez une autre ressource."}
    colonnes = profil.get("profile", {}).get("columns", {})

    apercu = _appeler(f"{API_TABULAR}/{resource_id}/data/?page_size=3")
    if "erreur" in apercu:
        return apercu

    # Les colonnes sensibles (téléphone, e-mail...) sont masquées dans les exemples
    exemples = [
        {col: ("[masqué]" if RE_COLONNE_SENSIBLE.search(col) else val)
         for col, val in ligne.items() if col != "__id"}
        for ligne in apercu.get("data", [])
    ]
    colonnes_types = {nom: info.get("python_type") for nom, info in colonnes.items()}
    return {
        "resource_id": resource_id,
        "nombre_de_lignes": apercu.get("meta", {}).get("total"),
        "colonnes": colonnes_types,
        **classer_colonnes(colonnes_types),
        "exemples": exemples,
    }


def agreger(resource_id, colonne_groupe, operation="compte", colonne_valeur="",
            filtre_colonne="", filtre_valeur=""):
    """Regroupe les lignes par colonne_groupe et calcule l'opération, côté serveur.

    Exemple : agreger(id, "libdepartement", "compte") -> nombre de lignes par département.
    """
    # --- Vérification des arguments fournis par le modèle ---
    if not RE_ID_RESSOURCE.match(resource_id or ""):
        return {"erreur": f"Identifiant de ressource invalide : '{resource_id}' (format UUID attendu)."}
    if operation not in OPERATIONS:
        return {"erreur": f"Opération inconnue : '{operation}'. Choix possibles : {list(OPERATIONS)}."}
    if operation != "compte" and not colonne_valeur:
        return {"erreur": f"L'opération '{operation}' nécessite colonne_valeur (colonne numérique)."}
    for colonne in (colonne_groupe, colonne_valeur, filtre_colonne):
        if colonne and not RE_COLONNE.match(colonne):
            return {"erreur": f"Nom de colonne invalide : '{colonne}'."}
    if bool(filtre_colonne) != bool(filtre_valeur):
        return {"erreur": "filtre_colonne et filtre_valeur doivent être fournis ensemble."}

    # --- Construction de la requête Tabular : ?groupe__groupby&valeur__operation ---
    colonne_calcul = colonne_valeur if operation != "compte" else "__id"
    cle_resultat = f"{colonne_calcul}__{OPERATIONS[operation]}"
    requete = f"{quote(colonne_groupe)}__groupby&{quote(cle_resultat)}&page_size=200"
    if filtre_colonne:
        requete += f"&{quote(filtre_colonne)}__exact={quote(filtre_valeur)}"

    resultat = _appeler(f"{API_TABULAR}/{resource_id}/data/?{requete}")
    if "erreur" in resultat:
        return {"erreur": "Agrégation impossible : vérifiez les noms de colonnes avec decrire_ressource. "
                          f"Détail : {resultat['erreur'][:150]}"}

    # --- Mise en forme : groupes triés du plus grand au plus petit ---
    groupes = sorted(
        ({"groupe": ligne.get(colonne_groupe), "valeur": ligne.get(cle_resultat)}
         for ligne in resultat.get("data", [])),
        key=lambda g: g["valeur"] if isinstance(g["valeur"], (int, float)) else float("-inf"),
        reverse=True,
    )
    reponse = {
        "methode": {"regroupement": colonne_groupe,
                    # Description exacte du calcul : le rédacteur ne doit pas inventer de méthode
                    "calcul": ("nombre de lignes du fichier par groupe (sans dédoublonnage)"
                               if operation == "compte"
                               else f"{operation} de la colonne {colonne_valeur} par groupe"),
                    "filtre": f"{filtre_colonne} = {filtre_valeur}" if filtre_colonne else None},
        "nombre_de_groupes": len(groupes),
        "groupes": groupes[:MAX_GROUPES],
    }
    if len(groupes) > MAX_GROUPES:
        reponse["remarque"] = f"Seuls les {MAX_GROUPES} premiers groupes sont affichés."
    if operation == "compte":
        reponse["total"] = sum(g["valeur"] for g in groupes if isinstance(g["valeur"], int))
        petits = [g["groupe"] for g in groupes
                  if isinstance(g["valeur"], int) and g["valeur"] < SEUIL_PETIT_EFFECTIF]
        if petits:
            reponse["prudence"] = (f"Effectifs inférieurs à {SEUIL_PETIT_EFFECTIF} pour {petits[:10]} : "
                                   "chiffres fragiles, à interpréter avec prudence.")
    return reponse


def chercher(requete):
    """Recherche de jeux de données par mots-clés (API REST du catalogue)."""
    resultat = _appeler(f"{API_CATALOGUE}/datasets/?q={quote(requete)}&page_size=5")
    if "erreur" in resultat:
        return resultat
    return [
        {"titre": jeu["title"], "dataset_id": jeu["id"],
         "organisation": (jeu.get("organization") or {}).get("name"),
         "mise_a_jour": (jeu.get("last_update") or "")[:10],
         "url": jeu.get("page")}
        for jeu in resultat.get("data", [])
    ]


def lister(dataset_id):
    """Ressources (fichiers) d'un jeu de données (API REST du catalogue)."""
    if not RE_ID_JEU.match(dataset_id or ""):
        return {"erreur": f"Identifiant de jeu de données invalide : '{dataset_id}'."}
    jeu = _appeler(f"{API_CATALOGUE}/datasets/{dataset_id}/")
    if "erreur" in jeu:
        return jeu
    ressources = [{"resource_id": r["id"], "titre": r["title"], "format": r.get("format")}
                  for r in jeu.get("resources", [])]
    ressources.sort(key=lambda r: str(r.get("format") or "").lower() not in {"csv", "xlsx", "xls"})
    return {
        "titre": jeu.get("title"),
        "url": jeu.get("page"),
        "mise_a_jour": (jeu.get("last_update") or "")[:10],
        "ressources": ressources,
    }


def exporter(titre, contenu):
    """Écrit le rapport en Markdown dans exports/. Appelée seulement après validation humaine.

    Dernière protection avant d'écrire sur le disque : les données personnelles éventuellement
    présentes dans le titre ou le contenu (téléphone, e-mail, n° de sécurité sociale) sont masquées.
    """
    titre, trouvees_titre = masquer_donnees_personnelles(titre)
    contenu, trouvees_contenu = masquer_donnees_personnelles(contenu)
    masquees = sorted(set(trouvees_titre + trouvees_contenu))
    DOSSIER_EXPORTS.mkdir(exist_ok=True)
    # Nom de fichier sans accents : « département » -> « departement »
    sans_accents = unicodedata.normalize("NFKD", titre).encode("ascii", "ignore").decode()
    nom_court = re.sub(r"[^a-z0-9]+", "-", sans_accents.lower()).strip("-")[:40] or "rapport"
    fichier = DOSSIER_EXPORTS / f"{datetime.now():%Y%m%d-%H%M%S}_{nom_court}.md"
    fichier.write_text(
        f"# {titre}\n\n{contenu}\n\n---\n"
        f"Rapport généré par Data'Explorer le {datetime.now():%d/%m/%Y à %H:%M}. "
        "Données publiques issues de data.gouv.fr (Licence Ouverte).\n",
        encoding="utf-8",
    )
    confirmation = {"confirmation": f"Rapport enregistré : exports/{fichier.name}"}
    if masquees:
        confirmation["donnees_masquees"] = masquees
    return confirmation


def classer_colonnes(colonnes):
    """Repère les colonnes utiles à une agrégation géographique sans connaître le domaine."""
    territoriales = [nom for nom, type_col in colonnes.items()
                     if RE_COLONNE_TERRITOIRE.search(nom)]
    numeriques = [nom for nom, type_col in colonnes.items()
                  if RE_TYPE_NUMERIQUE.search(str(type_col))]
    return {
        "colonnes_territoriales": territoriales,
        "colonnes_numeriques": numeriques,
        "evaluable_geographiquement": bool(territoriales),
    }


# =============================================================================
# OUTILS CREWAI
# =============================================================================

@tool("rechercher_guide")
def rechercher_guide(requete: str) -> str:
    """Recherche dans le guide de la cellule : mots-clés conseillés par thème, utilisation de
    data.gouv.fr, définitions des indicateurs (taux, densité, médiane, FINESS), règles de
    prudence statistique (petits effectifs, causalité, fraîcheur), périmètre et interdits de
    l'assistant. requete : une phrase courte et précise."""
    return en_texte([
        {"source": f"{r['source']} — {r['section']}", "extrait": r["texte"], "score": r["score"]}
        for r in rechercher(requete, k=3)
    ])


@tool("decrire_ressource")
def decrire_ressource(resource_id: str) -> str:
    """Décrit un fichier CSV/XLSX de data.gouv.fr : noms et types des colonnes, nombre de lignes,
    3 lignes d'exemple. À utiliser AVANT agreger_ressource pour connaître les noms exacts
    des colonnes. resource_id : identifiant de la ressource (UUID)."""
    return en_texte(decrire(resource_id))


@tool("agreger_ressource")
def agreger_ressource(resource_id: str, colonne_groupe: str, operation: str = "compte",
                      colonne_valeur: str = "", filtre_colonne: str = "", filtre_valeur: str = "") -> str:
    """Calcule un agrégat sur un fichier CSV/XLSX de data.gouv.fr, côté serveur.
    colonne_groupe : colonne de regroupement (ex. libellé du département).
    operation : compte, somme, moyenne, min ou max.
    colonne_valeur : colonne numérique (obligatoire sauf pour compte).
    filtre_colonne / filtre_valeur : filtre optionnel d'égalité exacte (ex. une commune).
    Les noms de colonnes doivent être exactement ceux donnés par decrire_ressource."""
    return en_texte(agreger(resource_id, colonne_groupe, operation, colonne_valeur,
                            filtre_colonne, filtre_valeur))


@tool("chercher_jeux")
def chercher_jeux(requete: str) -> str:
    """Recherche des jeux de données sur data.gouv.fr. requete : un ou deux mots-clés courts
    (ex. pharmacies, vaccination grippe). Renvoie titre, identifiant, organisation, date, lien."""
    return en_texte(chercher(requete))


@tool("lister_ressources")
def lister_ressources(dataset_id: str) -> str:
    """Liste les fichiers (ressources) d'un jeu de données data.gouv.fr, avec leur identifiant
    et leur format. dataset_id : identifiant du jeu de données (24 caractères)."""
    return en_texte(lister(dataset_id))


@tool("exporter_rapport")
def exporter_rapport(titre: str, contenu: str) -> str:
    """Enregistre la réponse finale sous forme de rapport Markdown dans le dossier exports/.
    À utiliser UNIQUEMENT si l'utilisateur a explicitement demandé un export ou un rapport.
    Action sensible : elle est soumise à la validation de l'utilisateur."""
    return en_texte(exporter(titre, contenu))
