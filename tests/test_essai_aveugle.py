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
        self.recus, self.demandes_g2 = [], []

    def rediger(self, consigne, question, passages):
        if not passages:        # consigne du groupe 2 : les sources sont dans la demande, pas en pièces jointes
            self.demandes_g2.append(question)
            return Reponse("Nous mettons en place une équipe dédiée et encadrée. [S1] [À COMPLÉTER : effectif]", [], cout_usd=0.02)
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


FAUX_GROUPE2 = {
    "analyse_dce.py": """TEXTE_LISIBLE = {'.pdf', '.docx', '.txt'}
def classer(chemin): return 'RC' if 'rc' in chemin.lower() else 'AUTRE'
def detecter_lot(chemin): return None
""",
    "redaction_ia.py": """import analyse_dce
TYPES_DCE_UTILES = {'RC', 'CCTP'}
def decouper(pages, source, origine, taille=900):
    return [{'texte': p, 'source': source, 'page': i, 'origine': origine} for i, p in enumerate(pages, 1) if p.strip()]
class IndexBM25:
    def __init__(self, extraits): self.extraits = extraits
def rediger(fournisseur, index, critere, consignes='', lot=None, longueur=450):
    ex = [e for e in index.extraits if e['origine'] == 'archive'][:6] + [e for e in index.extraits if e['origine'] == 'dce'][:5]
    demande = f"{critere['libelle']} {consignes} {longueur} mots " + ' '.join(e['texte'][:300] for e in ex)
    r = fournisseur.generer('CONSIGNE GROUPE 2', demande)
    return {'texte': r['texte'], 'caracteres_envoyes': len(demande),
            'sources': [{'id': f'S{i}', 'origine': e['origine'], 'fichier': e['source'], 'page': e['page']} for i, e in enumerate(ex, 1)],
            'controle': {'sources_citees': ['S1'], 'sources_inconnues': [], 'paragraphes_sans_source': [], 'chiffres_non_sources': [],
                         'a_completer': 1}}
""",
}


def test_methode_du_groupe2_dans_les_memes_conditions(tmp_path):
    """Leur rédaction rejouée sur la même affaire : mêmes affaires cachées, même IA, même comparaison. Le code du
    groupe 2 est remplacé ici par un double de même forme ; SIE_GROUPE2_CODE=dossier fait tourner le vrai."""
    import os
    import sys
    code = Path(os.environ["SIE_GROUPE2_CODE"]) if os.getenv("SIE_GROUPE2_CODE") else tmp_path / "groupe2"
    if not os.getenv("SIE_GROUPE2_CODE"):
        code.mkdir()
        for nom, texte in FAUX_GROUPE2.items():
            (code / nom).write_text(texte, encoding="utf-8")
    archives = tmp_path / "archives"
    _memoire(archives / "25 10 ANCIENNE" / "6 Dossier de réponse" / "Offre", "Nous affectons une équipe dédiée et encadrée au chantier.")
    _memoire(archives / "26 99 ESSAI" / "6 Dossier de réponse" / "Offre", f"{REEL} {SECRET}")
    _memoire(archives / "27 01 FUTUR" / "6 Dossier de réponse" / "Offre", FUTUR)
    dce = tmp_path / "dce" / "26 99 ESSAI" / "4 DCE"
    dce.mkdir(parents=True)
    (dce / "RC reglement.txt").write_text("Règlement de la consultation. Le candidat décrit les moyens humains affectés au chantier. " * 5,
                                           encoding="utf-8")
    c = Consultation(dossier="x", criteres=[Critere(intitule="Valeur technique", ponderation=60, sous_criteres=[
        Critere(intitule="Moyens humains affectés au chantier", ponderation=30, sous_criteres=[Critere(intitule="Habilitations électriques")])])])
    faux = FauxRedacteur()
    m = Moteur(ConfigRAG(donnees=tmp_path / "donnees", base=str(tmp_path / "donnees" / "rag.sqlite"), archives=str(archives),
                         droits="ouverts"), encodeur=EncodeurHachage(), redacteur=faux)
    assert m.indexeur.synchroniser().statut == "termine"
    sortie = tmp_path / "resultats"
    try:
        code_retour = essai_aveugle.main(["--dce", str(tmp_path / "dce"), "--archives", str(archives), "--sortie", str(sortie),
                                          "--groupe2", str(code)], llm=object(), moteur=m, analyses={"26 99 ESSAI": c})
    finally:
        m.fermer()
        for nom in ("redaction_ia", "analyse_dce"):
            sys.modules.pop(nom, None)
        if str(code) in sys.path:
            sys.path.remove(str(code))
    assert code_retour == 0
    texte = (sortie / "aveugle_groupe2_26_99_ESSAI.txt").read_text(encoding="utf-8")
    assert "MÉTHODE DE RÉDACTION DU GROUPE 2" in texte and "ERREUR" not in texte and "PAS DE BROUILLON" not in texte
    assert "affaires disponibles : 1, dont 1 avec un mémoire retrouvé" in texte
    assert len(faux.demandes_g2) == 1 and "Habilitations électriques" in faux.demandes_g2[0]      # mêmes éléments attendus
    assert "secret" not in faux.demandes_g2[0] and "turquoise" not in faux.demandes_g2[0]            # affaires cachées jamais lues
    assert "équipe dédiée et encadrée au chantier" in faux.demandes_g2[0] and not faux.recus      # leur recherche, pas la nôtre
    assert "[REPRIS] Chef d'équipe habilité" in texte and "BILAN : 3 idées" in texte and "1100 mots" in texte and "1100 mots" in faux.demandes_g2[0]
    assert "écrit : aveugle_groupe2_26_99_ESSAI.txt" in (sortie / "essai_aveugle_groupe2_suivi.txt").read_text(encoding="utf-8")
