"""Le script d'essai réel (rag_sie/windows/essai_ia.py), déroulé ici avec des IA factices sur le dossier fictif."""
import importlib.util
import shutil
from pathlib import Path

RACINE = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("essai_ia", RACINE / "rag_sie" / "windows" / "essai_ia.py")
essai_ia = importlib.util.module_from_spec(spec)
spec.loader.exec_module(essai_ia)


class FauxLecteur:
    nom, externe, contexte_max = "faux-lecteur", True, 400_000
    dernier_cout, derniere_erreur = 0.31, None

    def json(self, consigne, contenu, schema=None, max_tokens=4000):
        if schema is None:      # classement d'une pièce douteuse
            return None
        i = contenu.index("Moyens humains")     # une phrase réelle du dossier fictif, citée telle quelle
        extrait = " ".join(contenu[i:i + 200].split()[:9])
        page = contenu[:i].count("\n[")
        return {"champs": [], "lots": [], "pieces_a_remettre": [], "remarques": ["Remarque d'essai."],
                "criteres": [{"intitule": "Moyens humains", "ponderation": "100", "niveau": 1, "page": page, "extrait": extrait}],
                "cadre_memoire": {"impose": False, "page": 0, "chapitres": []},
                "vigilances": [{"categorie": "site_occupe", "resume": "Point d'essai.", "page": page, "extrait": extrait}]}


class FauxControleur:
    nom, externe = "faux-controleur", True

    def structurer(self, consigne, contenu, schema, max_tokens=8000, effort=None):
        from rag_sie.redacteurs import Reponse
        n = contenu.count("\n[") + contenu.startswith("[")
        return Reponse("", cout_usd=0.05, donnees={"synthese": "Synthèse d'essai.", "constats": [
            {"point": i, "statut": "absent", "extrait": "", "commentaire": "Rien."} for i in range(1, n + 1)]})


def test_essai_de_bout_en_bout(tmp_path):
    dce = tmp_path / "dce" / "26 99 ESSAI" / "4 DCE"
    shutil.copytree(RACINE / "exemples" / "dce_fictif_valbourg", dce)
    reponse = tmp_path / "archives" / "26 99 ESSAI" / "6 Dossier de réponse" / "Offre"
    reponse.mkdir(parents=True)
    (reponse / "SIE-Memoire technique.txt").write_text("ignoré : pas un format de mémoire", encoding="utf-8")
    from docx import Document
    d = Document()
    for i in range(60):
        d.add_paragraph(f"Nous affectons au chantier une équipe dédiée, paragraphe {i}. [À COMPLÉTER : effectif]")
    d.save(reponse / "SIE-Memoire technique.docx")
    sortie = tmp_path / "resultats"
    code = essai_ia.main(["--dce", str(tmp_path / "dce"), "--archives", str(tmp_path / "archives"), "--sortie", str(sortie),
                          "--affaires", "26 99"], llm=FauxLecteur(), redacteur=FauxControleur())
    assert code == 0
    lecture = (sortie / "lecture_26_99_ESSAI.txt").read_text(encoding="utf-8")
    assert "FICHE DE RENSEIGNEMENT" in lecture and "faux-lecteur" in lecture and "coût 0.310 $" in lecture
    assert "POINTS DE VIGILANCE RELEVÉS PAR L'IA : 1" in lecture and "Remarque d'essai." in lecture and "ERREUR" not in lecture
    controle = (sortie / "controle_memoire_26_99_ESSAI.txt").read_text(encoding="utf-8")
    assert "SIE-Memoire technique.docx" in controle and "[ABSENT]" in controle and "60 [À COMPLÉTER]" in controle and "ERREUR" not in controle
    suivi = (sortie / "essai_ia_suivi.txt").read_text(encoding="utf-8")
    assert "Terminé. Coût estimé" in suivi and "0.36 $" in suivi


def test_une_erreur_est_ecrite_et_n_arrete_pas(tmp_path):
    class Casse(FauxLecteur):
        def json(self, *a, **k):
            raise RuntimeError("panne d'essai")

    (tmp_path / "dce" / "A" ).mkdir(parents=True)
    (tmp_path / "dce" / "A" / "RC.txt").write_text("Règlement de la consultation. Date limite de remise des offres : 12/01/2027 à 12h00.", encoding="utf-8")
    assert essai_ia.main(["--dce", str(tmp_path / "dce"), "--sortie", str(tmp_path / "r")], llm=Casse(), redacteur=FauxControleur()) == 0
    assert "panne d'essai" in (tmp_path / "r" / "lecture_A.txt").read_text(encoding="utf-8")
