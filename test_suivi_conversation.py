"""Tests de l'historique et des compteurs, sans Streamlit ni appel réseau."""

import unittest

from suivi_conversation import (calculer_statistiques, creer_echange,
                                 historique_pour_equipe, statut_reponse)


def resultat(reponse="Réponse sourcée", bloquee=False, raison=None, duree=10):
    return {"reponse": reponse, "bloquee": bloquee, "raison": raison,
            "duree_secondes": duree, "tokens": 42}


class TestSuiviConversation(unittest.TestCase):
    def test_conversation_vide(self):
        self.assertEqual(historique_pour_equipe([]), [])
        self.assertEqual(calculer_statistiques([]), {
            "questions": 0, "bloquees": 0, "erreurs": 0,
            "reussies": 0, "temps_moyen": None,
        })

    def test_compteurs_et_moyenne(self):
        echanges = [
            creer_echange("Question 1", resultat(duree=10)),
            creer_echange("Question 2", resultat(bloquee=True, duree=1)),
            creer_echange("Question 3", resultat(raison="erreur", duree=60)),
            creer_echange("Question 4", resultat(duree=20)),
        ]
        self.assertEqual(calculer_statistiques(echanges), {
            "questions": 4, "bloquees": 1, "erreurs": 1,
            "reussies": 2, "temps_moyen": 15.0,
        })

    def test_aucune_reponse_reussie(self):
        echanges = [creer_echange("Question", resultat(raison="erreur"))]
        self.assertIsNone(calculer_statistiques(echanges)["temps_moyen"])

    def test_historique_sans_blocages_ni_erreurs(self):
        echanges = [
            creer_echange("Question 1", resultat("Réponse 1")),
            creer_echange("Question 2", resultat(bloquee=True)),
            creer_echange("Question 3", resultat(raison="erreur")),
            creer_echange("Question 4", resultat("Réponse 4")),
        ]
        self.assertEqual(historique_pour_equipe(echanges), [
            ("Question 1", "Réponse 1"), ("Question 4", "Réponse 4"),
        ])
        # Les messages en échec restent disponibles pour l'affichage.
        self.assertEqual(len(echanges), 4)

    def test_masquage_question(self):
        echange = creer_echange("Contact : 06 12 34 56 78", resultat())
        self.assertIn("[TELEPHONE_MASQUÉ]", echange["question"])
        self.assertNotIn("06 12 34 56 78", historique_pour_equipe([echange])[0][0])

    def test_question_transmise_prioritaire(self):
        r = resultat()
        r["question_transmise"] = "Question normalisée"
        echange = creer_echange("Question originale", r)
        self.assertEqual(historique_pour_equipe([echange])[0][0], "Question normalisée")

    def test_metadonnees_conservees(self):
        r = resultat(duree=12)
        r["mode_rag"] = "FAISS"
        echange = creer_echange("Question", r)
        self.assertEqual(echange["resultat"], r)
        self.assertEqual(statut_reponse(echange["resultat"]), "reussie")


if __name__ == "__main__":
    unittest.main()
