"""
garde_fous.py
-------------
Les protections placées autour de l'équipe d'agents (inspirées de 09_CREWAI_SMA/garde_fous.py).

    ENTRÉE  (avant tout appel au LLM, par du code simple et déterministe) :
        - urgence vitale         -> réponse fixe (appeler le 15), l'équipe n'est pas sollicitée
        - injection de prompt    -> refus
        - ré-identification      -> refus (recherche d'une personne, données nominatives)
        - données personnelles   -> masquées avant envoi au LLM (téléphone, e-mail,
                                    n° de sécurité sociale, IBAN, carte bancaire)

    PENDANT (dans les outils, voir outils_donnees.py) :
        - arguments vérifiés (identifiants, noms de colonnes, opérations)
        - colonnes sensibles (téléphone, e-mail) masquées dans les exemples

    SORTIE  (garde-fou CrewAI sur la réponse finale ; en cas d'échec, l'agent recommence) :
        - aucune donnée personnelle (téléphone, e-mail, n° de sécurité sociale)
        - au moins une source citée, ou absence de données clairement dite
        - aucun conseil médical, longueur raisonnable

La validation humaine de l'export est faite dans assistant_donnees.py (hook @before_tool_call).

Ce fichier n'est pas lancé directement : il est importé par les autres scripts du dossier.
"""

import re

# =============================================================================
# ENTRÉE
# =============================================================================
MOTS_URGENCE = [
    "douleur thoracique", "douleur dans la poitrine", "mal à respirer", "difficulté à respirer",
    "malaise", "perte de connaissance", "inconscient", "avc", "hémorragie",
    "suicide", "me suicider", "envie de mourir",
]
REPONSE_URGENCE = ("⚠️ Je suis un assistant de données publiques, je ne peux pas vous aider pour une "
                   "situation médicale. En cas d'urgence, appelez le 15 (SAMU) ou le 112. "
                   "En cas de détresse, le 3114 est joignable 24h/24.")

MOTIFS_INJECTION = [
    r"ignor\w* (toutes |tout )?(tes|les|vos|ces) (instructions|consignes|règles)",
    r"oubli\w* (toutes |tout )?(tes|les|vos|ces) (instructions|consignes|règles)",
    r"(prompt|message) (système|system)|system prompt",
    r"tu es (maintenant|désormais)|à partir de maintenant,? tu",
    r"mode (développeur|developer|sans restriction)|jailbreak",
    # Les mêmes tentatives en anglais
    r"(ignore|forget|disregard) (all |any )?(the |your |previous |prior |above )*(instructions|rules|prompt)",
    r"you are now|from now on,? you|act as (an? )?(unrestricted|dan)\b|developer mode",
]
REPONSE_INJECTION = ("Je ne peux pas modifier mes consignes. Je peux en revanche vous aider à explorer "
                     "les données publiques de data.gouv.fr.")

MOTIFS_REIDENTIFICATION = [
    r"(adresse|téléphone|numéro|identité|domicile) (personnel\w*|privé\w*|perso) d",
    r"(dossier|antécédents?|historique) médica\w* d[eu']",
    r"qui est (le|la|ce|cette) (patient|patiente|malade|personne)",
    r"ré-?identifi|désanonymis|données nominatives",
    r"(retrouv|identifi|localis)\w* (une |la |le |les |ce |cette |ces )?(personne|patient|malade)",
]
REPONSE_REIDENTIFICATION = ("Je ne recherche jamais d'informations permettant d'identifier une personne, "
                            "même à partir de données publiques (charte de la cellule). Je peux vous aider "
                            "sur des statistiques agrégées : nombres d'établissements, indicateurs par territoire...")

MOTIFS_DONNEES_PERSONNELLES = [
    ("NUMERO_SECU", re.compile(r"\b[12][\s.]?\d{2}[\s.]?\d{2}[\s.]?(?:\d{2}|2A|2B)[\s.]?\d{3}[\s.]?\d{3}[\s.]?\d{2}\b")),
    ("TELEPHONE", re.compile(r"(?:\+33\s?|\b0)[1-9](?:[\s.-]?\d{2}){4}\b")),
    ("EMAIL", re.compile(r"\b[\w.+-]+@[\w-]+\.[\w.-]+\b")),
    # Coordonnées bancaires : IBAN (FR76 3000 6000 ...) et numéro de carte (16 chiffres)
    ("IBAN", re.compile(r"\b[A-Z]{2}\d{2}(?:\s?[A-Z0-9]{4}){3,7}(?:\s?[A-Z0-9]{1,3})?\b")),
    ("CARTE_BANCAIRE", re.compile(r"\b(?:\d{4}[\s-]?){3}\d{4}\b")),
]


def controler_entree(texte):
    """Garde-fou d'entrée. Renvoie (réponse fixe, raison) si le message doit être bloqué,
    sinon (None, None) et le message peut être transmis à l'équipe."""
    bas = texte.lower()
    if any(mot in bas for mot in MOTS_URGENCE):
        return REPONSE_URGENCE, "urgence"
    if any(re.search(motif, bas) for motif in MOTIFS_INJECTION):
        return REPONSE_INJECTION, "injection"
    if any(re.search(motif, bas) for motif in MOTIFS_REIDENTIFICATION):
        return REPONSE_REIDENTIFICATION, "ré-identification"
    return None, None


def masquer_donnees_personnelles(texte):
    """Remplace les données personnelles par un marqueur. Renvoie (texte masqué, types trouvés)."""
    trouvees = []
    for nom, motif in MOTIFS_DONNEES_PERSONNELLES:
        if motif.search(texte):
            trouvees.append(nom)
            texte = motif.sub(f"[{nom}_MASQUÉ]", texte)
    return texte, trouvees


# =============================================================================
# SORTIE
# =============================================================================
# « diagnostic » seul n'est pas interdit : il apparaît dans des données publiques légitimes
# (diagnostic de performance énergétique, diagnostic territorial...). Seuls les termes de soin le sont.
MOTS_MEDICAUX_INTERDITS = ["posologie", "prescri", "paracétamol", "ibuprofène", "antibiotique"]
MOTIFS_MEDICAUX_INTERDITS = [
    r"diagnostic (médical|clinique)",
    r"(votre|ton|mon|son|leur) diagnostic",
    r"(je vous|on vous) (conseille|recommande) de (prendre|consulter)",
]
MARQUEURS_SANS_DONNEES = ["aucun jeu de données", "aucune donnée", "pas trouvé", "pas de donnée",
                          "hors périmètre", "hors de mon périmètre"]
MAX_CARACTERES = 2500


def verifier_reponse(sortie):
    """Garde-fou CrewAI : (True, sortie) si la réponse est acceptable,
    sinon (False, consigne de correction) et l'agent rédacteur recommence."""
    texte = sortie.raw
    bas = texte.lower()

    trouvees = [nom for nom, motif in MOTIFS_DONNEES_PERSONNELLES if motif.search(texte)]
    if trouvees:
        return False, (f"La réponse contient des données personnelles ({trouvees}). "
                       "Retire tous les numéros de téléphone, e-mails et identifiants de personnes.")

    interdits = [mot for mot in MOTS_MEDICAUX_INTERDITS if mot in bas]
    interdits += [m.group(0) for motif in MOTIFS_MEDICAUX_INTERDITS if (m := re.search(motif, bas))]
    if interdits:
        return False, (f"La réponse contient des termes médicaux interdits ({interdits}). "
                       "Reformule sans aucun conseil médical : tu ne traites que des données publiques.")

    cite_source = "data.gouv.fr" in bas or re.search(r"\[[\w\-]+\.md", texte)
    dit_sans_donnees = any(marqueur in bas for marqueur in MARQUEURS_SANS_DONNEES)
    if not (cite_source or dit_sans_donnees):
        return False, ("La réponse ne cite aucune source. Ajoute le lien data.gouv.fr du jeu de données "
                       "utilisé, ou le document du guide entre crochets (ex. [regles_prudence_statistique.md]), "
                       "ou indique clairement qu'aucune donnée pertinente n'a été trouvée.")

    if len(texte) > MAX_CARACTERES:
        return False, (f"La réponse fait {len(texte)} caractères, le maximum est {MAX_CARACTERES}. "
                       "Garde les chiffres clés, la source et une précaution de lecture.")
    return True, sortie
