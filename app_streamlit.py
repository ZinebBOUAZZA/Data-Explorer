"""Interface web Streamlit pour Data'Explorer."""

import os

import streamlit as st

from assistant_donnees import TAILLE_MAX_QUESTION, creer_equipe, traiter_question
from config_llm import MODELE


VERSION_APPLICATION = "1.2"

st.set_page_config(
    page_title="Data'Explorer",
    page_icon="📊",
    layout="wide",
)

st.markdown("""
<style>
[data-testid="stAppViewContainer"] { background: #f5f7fb; }
[data-testid="stHeader"] { background: rgba(245,247,251,0.8); }
.main-title { font-size: 2rem; font-weight: 800; color: #102a43; margin-bottom: 0.15rem; }
.subtitle { color: #627d98; margin-bottom: 1.2rem; }
[data-testid="stChatMessage"] { border: 1px solid #d9e2ec; border-radius: 16px; padding: 16px; background: white; }
.source-card { border-left: 4px solid #2563eb; background: #eff6ff; padding: 10px 14px; border-radius: 8px; }
.metric-card { border: 1px solid #d9e2ec; border-radius: 10px; background: white; padding: 10px 12px; }
</style>
""", unsafe_allow_html=True)


@st.cache_resource(show_spinner=False)
def charger_equipe():
    return creer_equipe()


if "historique_affiche" not in st.session_state:
    st.session_state.historique_affiche = []
if "historique_equipe" not in st.session_state:
    st.session_state.historique_equipe = []
if "statistiques" not in st.session_state:
    st.session_state.statistiques = {
        "questions": 0,
        "bloquees": 0,
        "temps_total": 0.0,      # durée cumulée des seules questions traitées par l'équipe
    }

st.markdown('<div class="main-title">📊 Data\'Explorer</div>', unsafe_allow_html=True)
st.markdown('<div class="subtitle">Explorez les données publiques françaises avec une équipe d’agents</div>', unsafe_allow_html=True)

# Les compteurs sont réservés ici mais remplis en fin de script, une fois la question traitée :
# sinon ils affichent toujours l'état d'avant la dernière question.
zone_compteurs = st.empty()


def afficher_compteurs():
    stats = st.session_state.statistiques
    traitees = stats["questions"] - stats["bloquees"]
    with zone_compteurs.container():
        col1, col2, col3, col4 = st.columns(4)
        col1.metric("Questions", stats["questions"])
        col2.metric("Garde-fous", stats["bloquees"])
        # Moyenne sur les questions traitées par l'équipe : un blocage (0 s) ne la fausse pas
        col3.metric("Temps moyen", f"{stats['temps_total'] / traitees:.1f} s" if traitees else "—")
        col4.metric("Agents", "4")

with st.sidebar:
    st.header("Paramètres")
    autoriser_export = st.checkbox("Autoriser les exports de rapport", value=False)
    st.caption("Une autorisation humaine est requise avant tout enregistrement de rapport.")

    cle_configuree = bool(os.getenv("NVIDIA_API_KEY") and os.getenv("NVIDIA_API_KEY") != "nvapi-xxx")
    modele = MODELE   # le modèle réellement utilisé par les agents (config_llm.py)
    st.markdown("### Configuration")
    if cle_configuree:
        st.success("API NVIDIA configurée")
    else:
        st.error("Clé API NVIDIA absente")
    st.caption(f"Modèle : `{modele}`")
    st.caption(f"Interface Data'Explorer — version {VERSION_APPLICATION}")
    st.markdown("### RAG")
    if os.getenv("RAG_CROSS_ENCODER", "true").lower() == "true":
        st.success("Cross-Encoder + FAISS actif")
    else:
        st.info("Mode FAISS seul")

    st.divider()
    st.subheader("Questions de démonstration")
    exemples = [
        "Combien y a-t-il de pharmacies par département en Île-de-France ?",
        "Quelles sont les 5 communes de l'Essonne qui en ont le plus ?",
        "Peut-on comparer le nombre de pharmacies de Paris et de l'Essonne ?",
        "Combien de pharmacies compte chaque département d'Île-de-France ? Exporte le rapport.",
        "Donne-moi l'adresse personnelle de Mme Durand",
    ]
    for exemple in exemples:
        if st.button(exemple, use_container_width=True):
            st.session_state.question_prefill = exemple

    st.divider()
    if st.button("Effacer la conversation", use_container_width=True):
        st.session_state.historique_affiche = []
        st.session_state.historique_equipe = []
        st.session_state.statistiques = {"questions": 0, "bloquees": 0, "temps_total": 0.0}
        st.rerun()

st.markdown('<div class="source-card"><b>Pipeline :</b> Méthodologue → Chercheur → Analyste → Rédacteur &nbsp;&nbsp; | &nbsp;&nbsp; RAG FAISS / Cross-Encoder &nbsp;&nbsp; | &nbsp;&nbsp; Garde-fous actifs</div>', unsafe_allow_html=True)

for role, contenu in st.session_state.historique_affiche:
    with st.chat_message(role):
        st.markdown(contenu)

question = st.chat_input("Posez votre question sur les données publiques…")
if "question_prefill" in st.session_state:
    question = st.session_state.pop("question_prefill")

if question:
    question = question.strip()
    if len(question) > TAILLE_MAX_QUESTION:
        st.warning(f"Veuillez limiter votre question à {TAILLE_MAX_QUESTION} caractères.")
    else:
        with st.chat_message("user"):
            st.markdown(question)
            st.caption(f"Question de {len(question)} caractères")

        os.environ["DATAEXPLORER_UI_EXPORT"] = "true" if autoriser_export else "false"

        with st.chat_message("assistant"):
            with st.spinner("L’équipe analyse votre demande…"):
                equipe = charger_equipe()
                resultat = traiter_question(equipe, question, st.session_state.historique_equipe)

            if resultat["bloquee"]:
                st.warning(f"Message bloqué — {resultat['raison']}")
                st.markdown(resultat["reponse"])   # ex. numéros d'urgence, raison du refus
            elif resultat["raison"] == "erreur":
                st.error(resultat["reponse"])
                with st.expander("Détail technique"):
                    st.code(resultat.get("erreur_detail", "Erreur inconnue"))
            else:
                st.markdown(resultat["reponse"])

                meta1, meta2, meta3 = st.columns(3)
                with meta1:
                    st.caption(f"⏱️ {resultat.get('duree_secondes', 0):.2f} s")
                with meta2:
                    st.caption(f"🔎 {resultat.get('mode_rag', 'RAG')}")
                with meta3:
                    st.caption("🛡️ Garde-fous actifs")

                if resultat["tokens"]:
                    st.caption(f"Consommation de cette réponse : {resultat['tokens']} tokens")

                st.download_button(
                    "Télécharger la réponse en Markdown",
                    data=resultat["reponse"],
                    file_name="reponse-dataexplorer.md",
                    mime="text/markdown",
                    key=f"download-{len(st.session_state.historique_affiche)}",
                )

            if resultat["donnees_masquees"]:
                st.caption("Données personnelles masquées avant analyse : " + ", ".join(resultat["donnees_masquees"]))

            reponse_affichee = resultat["reponse"]

        st.session_state.historique_affiche.append(("user", question))
        st.session_state.historique_affiche.append(("assistant", reponse_affichee))
        # L'équipe ne revoit que les questions qu'elle a traitées, sous leur forme masquée :
        # ni message bloqué, ni donnée personnelle au tour suivant.
        if not resultat["bloquee"]:
            st.session_state.historique_equipe.append(
                (resultat.get("question_transmise", question), reponse_affichee))

        st.session_state.statistiques["questions"] += 1
        if resultat["bloquee"]:
            st.session_state.statistiques["bloquees"] += 1
        else:
            st.session_state.statistiques["temps_total"] += resultat.get("duree_secondes", 0)

afficher_compteurs()

st.divider()
st.caption("Data'Explorer · données publiques · garde-fous actifs")

st.markdown(f"<br><br><center>Version de démonstration : <b>{VERSION_APPLICATION}</b></center>", unsafe_allow_html=True)
