"""L'essai à l'aveugle (rag_sie/windows/essai_aveugle.py), déroulé avec une IA factice sur des archives fictives."""
import importlib.util
import re
from pathlib import Path

from rag_sie.config import ConfigRAG
from rag_sie.demo import generer
from rag_sie.encodeurs import EncodeurHachage
from rag_sie.moteur import Moteur
from rag_sie.redacteurs import Citation, Reponse
from sie_tender.models import Consultation, Critere

RACINE = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("essai_aveugle", RACINE / "rag_sie" / "windows" / "essai_aveugle.py")
essai_aveugle = importlib.util.module_from_spec(spec)
spec.loader.exec_module(essai_aveugle)

REEL = "Nous affectons au chantier un chef d'équipe habilité B2V présent chaque jour sur le site."
SECRET = "Le planning de cette affaire rejouée prévoit un phasage secret en trois zones bleues."
FUTUR = "Une affaire plus récente décrit un phasage turquoise que personne ne connaissait à l'époque."


class FauxRedacteur:
    nom, externe = "faux", True

    def __init__(self):
        self.recus = []

    def rediger(self, consigne, question, passages):
        self.recus += passages
        vrai = " ".join(passages[0].texte.split()[:10])
        return Reponse(f"Nous mettons en place une équipe dédiée et encadrée. {vrai} [À COMPLÉTER : effectif]",
                       [Citation(0, vrai)], cout_usd=0.02)

    def structurer(self, consigne, contenu, schema, max_tokens=8000, effort=None):
        assert "=== MÉMOIRE RÉEL ===" in contenu and REEL in contenu
        return Reponse("", cout_usd=0.03, donnees={"avis": "Base de travail correcte.", "ajouts": [
            {"idee": "Équipe dédiée", "extrait_brouillon": "une équipe dédiée et encadrée"},
            {"idee": "Ajout inventé", "extrait_brouillon": "phrase que le brouillon ne contient pas du tout"}], "idees": [
            {"idee": "Chef d'équipe habilité", "extrait_reel": "un chef d'équipe habilité B2V présent chaque jour", "statut": "repris",
             "extrait_brouillon": "une équipe dédiée et encadrée"},
            {"idee": "Reprise non prouvée", "extrait_reel": "présent chaque jour sur le site", "statut": "repris",
             "extrait_brouillon": "phrase que le brouillon ne contient pas du tout"},
            {"idee": "Phasage", "extrait_reel": "un phasage secret en trois zones bleues", "statut": "absent", "extrait_brouillon": ""},
            {"idee": "Idée inventée", "extrait_reel": "phrase absente du mémoire réellement rendu", "statut": "absent",
             "extrait_brouillon": ""}]})


def _memoire(dossier: Path, phrase: str) -> None:
    from docx import Document
    dossier.mkdir(parents=True)
    d = Document()
    d.add_heading("1 Moyens humains", 1)
    for i in range(30):
        d.add_paragraph(f"{phrase} Paragraphe {i} du mémoire, équipe, habilitations et encadrement du chantier.")
    d.save(dossier / "SIE-Memoire technique.docx")


def test_affaires_cachees_et_chapitres():
    toutes = ["22 003 Lycée", "25 013 Hôpital", "25 015 ENS", "25 020 Gymnase", "26 001 Mairie", "Divers"]
    assert essai_aveugle.affaires_a_cacher("25 015 ENS", toutes) == ["25 015 ENS", "25 020 Gymnase", "26 001 Mairie"]
    c = Consultation(dossier="x", criteres=[
        Critere(intitule="Prix des prestations", ponderation=40),
        Critere(intitule="Valeur technique", ponderation=60, sous_criteres=[
            Critere(intitule="Moyens humains", ponderation=30, sous_criteres=[Critere(intitule="Habilitations")]),
            Critere(intitule="Planning", ponderation=30)])])
    s = essai_aveugle.sections_a_rediger(c)
    assert [x["titre"] for x in s] == ["Moyens humains", "Planning"]
    assert s[0]["critere"] == "Valeur technique : Moyens humains" and s[0]["exigences"] == ["Habilitations"]


def test_essai_a_l_aveugle(tmp_path):
    archives = generer(tmp_path / "archives")
    _memoire(archives / "26 99 ESSAI" / "6 Dossier de réponse" / "Offre", f"{REEL} {SECRET}")
    _memoire(archives / "27 01 FUTUR" / "6 Dossier de réponse" / "Offre", FUTUR)
    (tmp_path / "dce" / "26 99 ESSAI" / "4 DCE").mkdir(parents=True)
    analyses = tmp_path / "analyses"
    analyses.mkdir()
    c = Consultation(dossier="x", criteres=[Critere(intitule="Prix", ponderation=40), Critere(intitule="Valeur technique", ponderation=60, sous_criteres=[
        Critere(intitule="Moyens humains affectés au chantier", ponderation=30, sous_criteres=[Critere(intitule="Habilitations électriques")]),
        Critere(intitule="Planning et phasage des travaux", ponderation=30)])])
    (analyses / "analyse_26_99_ESSAI.json").write_text(c.model_dump_json(), encoding="utf-8")
    faux = FauxRedacteur()
    m = Moteur(ConfigRAG(donnees=tmp_path / "donnees", base=str(tmp_path / "donnees" / "rag.sqlite"), archives=str(archives),
                         droits="fichier"), encodeur=EncodeurHachage(), redacteur=faux)
    assert m.indexeur.synchroniser().statut == "termine"
    assert {"26 99 ESSAI", "27 01 FUTUR"} <= set(m.entrepot.affaires())
    sortie = tmp_path / "resultats"
    try:
        code = essai_aveugle.main(["--dce", str(tmp_path / "dce"), "--archives", str(archives), "--sortie", str(sortie),
                                   "--analyses", str(analyses)], llm=object(), moteur=m)
    finally:
        m.fermer()
    assert code == 0
    texte = (sortie / "aveugle_26_99_ESSAI.txt").read_text(encoding="utf-8")
    assert "ERREUR" not in texte and "SIE-Memoire technique.docx" in texte
    assert "Affaires cachées : 2 (l'affaire rejouée et 1 plus récente(s))" in texte
    assert "aucun passage ne vient d'une affaire cachée" in texte
    assert faux.recus and not any("secret" in p.texte or "turquoise" in p.texte for p in faux.recus)   # le mémoire caché n'est jamais lu
    assert "CHAPITRE 1 : Moyens humains affectés au chantier" in texte and "CHAPITRE 2 : Planning et phasage" in texte
    assert "[REPRIS] Chef d'équipe habilité" in texte and "[À VÉRIFIER] Reprise non prouvée" in texte and "[ABSENT] Phasage" in texte
    assert "Idée inventée" not in texte and "1 écartée(s) faute de phrase exacte" in texte
    assert "+ Équipe dédiée" in texte and "Ajout inventé" not in texte
    assert "BILAN : 6 idées relevées dans le mémoire réel, dont 2 reprise(s), 2 absente(s), 2 à vérifier." in texte
    assert re.search(r"coût 0\.10 \$", texte)                       # 2 brouillons à 0,02 et 2 comparaisons à 0,03
    assert "Terminé. Coût estimé" in (sortie / "essai_aveugle_suivi.txt").read_text(encoding="utf-8")
