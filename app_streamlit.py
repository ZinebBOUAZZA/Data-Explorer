"""Interface web Streamlit pour Data'Explorer."""

import os

import streamlit as st

from assistant_donnees import creer_equipe, traiter_question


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
</style>
""", unsafe_allow_html=True)


@st.cache_resource(show_spinner=False)
def charger_equipe():
    return creer_equipe()


if "historique" not in st.session_state:
    st.session_state.historique = []

st.markdown('<div class="main-title">📊 Data\'Explorer</div>', unsafe_allow_html=True)
st.markdown('<div class="subtitle">Explorez les données publiques françaises avec une équipe d’agents</div>', unsafe_allow_html=True)

with st.sidebar:
    st.header("Paramètres")
    autoriser_export = st.checkbox("Autoriser les exports de rapport", value=False)
    st.caption("Une autorisation humaine est requise avant tout enregistrement de rapport.")

    st.divider()
    st.subheader("Questions de démonstration")
    exemples = [
        "Combien y a-t-il de pharmacies par département en Île-de-France ?",
        "Quelles sont les 5 communes de l'Essonne qui en ont le plus ?",
        "Peut-on comparer le nombre de pharmacies de Paris et de l'Essonne ?",
    ]
    for exemple in exemples:
        if st.button(exemple, use_container_width=True):
            st.session_state.question_prefill = exemple

st.markdown('<div class="source-card">🔒 L’outil traite uniquement des données publiques et applique des garde-fous contre les urgences, injections et données personnelles.</div>', unsafe_allow_html=True)

for role, contenu in st.session_state.historique:
    with st.chat_message(role):
        st.markdown(contenu)

question = st.chat_input("Posez votre question sur les données publiques…")
if "question_prefill" in st.session_state:
    question = st.session_state.pop("question_prefill")

if question:
    with st.chat_message("user"):
        st.markdown(question)

    os.environ["DATAEXPLORER_UI_EXPORT"] = "true" if autoriser_export else "false"

    with st.chat_message("assistant"):
        with st.spinner("L’équipe analyse votre demande…"):
            equipe = charger_equipe()
            resultat = traiter_question(equipe, question, st.session_state.historique)

        if resultat["bloquee"]:
            st.warning(f"Message bloqué — {resultat['raison']}")
        elif resultat["raison"] == "erreur":
            st.error(resultat["reponse"])
            with st.expander("Détail technique"):
                st.code(resultat.get("erreur_detail", "Erreur inconnue"))
        else:
            st.markdown(resultat["reponse"])

        if resultat["donnees_masquees"]:
            st.caption("Données personnelles masquées avant analyse : " + ", ".join(resultat["donnees_masquees"]))

        reponse_affichee = resultat["reponse"]

    st.session_state.historique.append(("user", question))
    st.session_state.historique.append(("assistant", reponse_affichee))
