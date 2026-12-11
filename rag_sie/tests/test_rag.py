"""Tests du moteur RAG sur les archives fictives (aucune donnée SIE, aucun appel extérieur).

    python -m pytest rag_sie/tests -q
    SIE_RAG_TEST_PG=postgresql://sie:sie@localhost/sie_rag python -m pytest rag_sie/tests -q   (avec PostgreSQL)
"""
from __future__ import annotations

import json
import os
import re
import shutil
from pathlib import Path
from types import SimpleNamespace

import pytest

from rag_sie.config import ConfigRAG
from rag_sie.decoupage import blocs, lire_docx_titres, sections, titre_de_ligne
from rag_sie.demo import AFFAIRES, JEU_DEMO, generer
from rag_sie.droits import DroitsFichier, Utilisateur, analyser_icacls, autorise
from rag_sie.encodeurs import EncodeurHachage
from rag_sie.entrepot import Filtre
from rag_sie.evaluation import evaluer
from rag_sie.exclusions import envoyable, raison_exclusion
from rag_sie.moteur import Moteur
from rag_sie.redacteurs import (AucunRedacteur, BedrockRedacteur, Citation, ErreurAutorisation, OpenAIRedacteur, Passage,
                                Reponse, _Claude, redacteur)
from rag_sie.redaction import DemandeSection, rediger

EHPAD, GYMNASE, CONFIDENTIEL = AFFAIRES[1]["dossier"], AFFAIRES[2]["dossier"], AFFAIRES[9]["dossier"]
BE = Utilisateur("SIE\\jdupont", ["SIE\\BE"])
DIRECTION = Utilisateur("SIE\\mdurand", ["SIE\\Direction"])


@pytest.fixture(scope="session")
def modele_archives(tmp_path_factory) -> Path:
    return generer(tmp_path_factory.mktemp("modele") / "archives")


def _base(tmp_path: Path) -> str:
    url = os.getenv("SIE_RAG_TEST_PG")
    if not url:
        return str(tmp_path / "donnees" / "rag.sqlite")
    import psycopg
    with psycopg.connect(url, autocommit=True) as cx:
        cx.execute("DROP TABLE IF EXISTS rag_blocs, rag_sections, rag_documents, rag_meta CASCADE")
    return url


@pytest.fixture
def moteur(tmp_path, modele_archives):
    archives = tmp_path / "archives"
    shutil.copytree(modele_archives, archives)
    cfg = ConfigRAG(donnees=tmp_path / "donnees", base=_base(tmp_path), archives=str(archives), droits="fichier")
    m = Moteur(cfg, encodeur=EncodeurHachage(), redacteur=AucunRedacteur())
    cr = m.indexeur.synchroniser()
    assert cr.statut == "termine", cr.message
    yield m
    m.fermer()


# --- découpage ---------------------------------------------------------------------------
def test_titres_et_chemins():
    assert titre_de_ligne("3.2 Habilitations électriques") == (2, "3.2 Habilitations électriques")
    assert titre_de_ligne("CHAPITRE 2 - MOYENS HUMAINS")[0] == 1
    assert titre_de_ligne("## Planning") == (2, "Planning")
    assert titre_de_ligne("2. Les clapets sont remplacés par des modèles motorisés.") is None   # phrase, pas un titre
    assert titre_de_ligne("1.2 Chemins de câbles 300 mm 240 ml") is None                         # ligne de bordereau
    secs = sections([(1, "3 Moyens humains\nNous affectons une équipe.\n3.1 Habilitations\nTous les compagnons sont habilités B2V."),
                     (2, "4 Planning\nLe chantier dure six semaines.")])
    assert [s.chemin for s in secs] == ["3 Moyens humains", "3 Moyens humains > 3.1 Habilitations", "4 Planning"]
    assert secs[2].page == 2


def test_long_paragraphe_coupe_avec_recouvrement():
    secs = sections([(1, "1 Méthodologie\n" + " ".join(f"mot{i}" for i in range(700)))])
    bl = blocs(secs, taille=300, recouvrement=40)
    assert len(bl) == 3 and bl[1].texte.split()[0] == "mot260"
    assert all(b.chemin == "1 Méthodologie" for b in bl)


def test_docx_titres_par_style(modele_archives):
    pages = lire_docx_titres(modele_archives / EHPAD / "Memoire" / "memoire_technique_definitif.docx")
    texte = "\n".join(t for _, t in pages)
    assert "## 2.2 Contraintes du site" in texte


# --- exclusions et droits ----------------------------------------------------------------
def test_exclusions():
    assert raison_exclusion("2022_x/Memoire/CV_Jean_Martin.docx") == "CV"
    assert raison_exclusion("2022_x/RH/bulletin_de_paie_mars.pdf") == "paie ou banque"
    assert raison_exclusion("2022_x/Memoire/memoire_technique.docx") is None
    assert raison_exclusion("2022_x/notes_internes.docx", ["notes internes"]) is not None
    assert not envoyable("2022_x/DPGF_lot1.xlsx", "prix")
    assert not envoyable("2022_x/devis_fournisseur.pdf", "autre")
    assert envoyable("2022_x/memoire.docx", "memoire")


def test_icacls():
    chemin = r"\\srv\memoires\2023\memoire.docx"
    sortie = (f"{chemin} SIE\\BE:(I)(RX)\n                     SIE\\Stagiaires:(DENY)(R)\n"
              "                     BUILTIN\\Administrateurs:(I)(F)\n                     AUTORITE NT\\Système:(I)(F)\n"
              "                     SIE\\Compta:(I)(W)\n\n1 fichiers correctement traités ; échec du traitement de 0 fichiers")
    assert analyser_icacls(sortie, chemin) == ["builtin\\administrateurs", "sie\\be"]
    assert analyser_icacls(f"{chemin} Tout le monde:(RX)\n", chemin) == ["*"]


def test_droits_fichier_et_autorisation(modele_archives):
    d = DroitsFichier(modele_archives)
    assert d.comptes(modele_archives / CONFIDENTIEL / "Memoire" / "memoire_technique_definitif.docx") == ["sie\\direction"]
    assert d.comptes(modele_archives / EHPAD / "Memoire" / "memoire_technique_definitif.docx") == ["*"]
    assert autorise(DIRECTION, ["sie\\direction"]) and not autorise(BE, ["sie\\direction"])
    assert autorise(Utilisateur("x", ["Direction"]), ["sie\\direction"])     # groupe transmis sans domaine
    assert not autorise(Utilisateur("x", [], admin=True), ["sie\\direction"])  # l'admin ne lit pas tout


# --- synchronisation ---------------------------------------------------------------------
def test_premiere_synchronisation(moteur):
    st = moteur.entrepot.stats()
    assert st["affaires"] == 10 and st["exclus"] == 1          # le CV
    assert st["par_type"] == {"memoire": 14, "prix": 1}
    etat = moteur.etat_synchro.lire()
    assert etat["dernier_succes"] and etat["nb_fichiers"] == 16 and not etat["en_cours"]


def test_synchronisation_incrementale(moteur):
    racine = Path(moteur.config.archives)
    ix = moteur.indexeur
    cr = ix.synchroniser()
    assert (cr.ajoutes, cr.modifies, cr.deplaces, cr.supprimes, cr.inchanges) == (0, 0, 0, 0, 16)
    # modification
    f = racine / GYMNASE / "Memoire" / "memoire_technique_definitif.docx"
    import docx
    d = docx.Document(str(f))
    d.add_heading("7 Variante", 1)
    d.add_paragraph("Nous proposons en variante des projecteurs à optique asymétrique pour limiter l'éblouissement des joueurs.")
    d.save(str(f))
    os.utime(f, (f.stat().st_atime, f.stat().st_mtime + 5))
    cr = ix.synchroniser()
    assert cr.modifies == 1 and cr.ajoutes == 0
    assert any("asymétrique" in b.texte for b in moteur.recherche.chercher("optique asymétrique éblouissement", Filtre(utilisateur=BE), k=3))
    # déplacement (renommage du dossier d'affaire) : rien n'est relu
    shutil.move(str(racine / EHPAD), str(racine / "2017_ehpad_tilleuls_renomme"))
    cr = ix.synchroniser()
    assert cr.deplaces == 1 and cr.ajoutes == 0 and cr.supprimes == 0, cr
    res = moteur.recherche.chercher("continuité du système de sécurité incendie résidents", Filtre(utilisateur=BE), k=3)
    affaires = {b.affaire for b in res}
    assert "2017_ehpad_tilleuls_renomme" in affaires and EHPAD not in affaires
    # suppression
    (racine / GYMNASE / "DPGF_lot_electricite.xlsx").unlink()
    cr = ix.synchroniser()
    assert cr.supprimes == 1
    assert moteur.entrepot.stats()["par_type"].get("prix") is None


def test_changement_de_droits(moteur):
    racine = Path(moteur.config.archives)
    filtre = Filtre(utilisateur=BE)
    assert any(b.affaire == GYMNASE for b in moteur.recherche.chercher("éclairage LED aire de jeu gymnase", filtre, k=5))
    (racine / GYMNASE / "_droits.json").write_text(json.dumps({"lecture": ["SIE\\Direction"]}))
    cr = moteur.indexeur.synchroniser()
    assert cr.droits_modifies >= 2
    assert not any(b.affaire == GYMNASE for b in moteur.recherche.chercher("éclairage LED aire de jeu gymnase", filtre, k=10))


def test_gardes_fous(moteur, tmp_path):
    racine = Path(moteur.config.archives)
    # partage vide ou débranché : on ne vide pas l'index
    vide = tmp_path / "vide"
    vide.mkdir()
    cr = moteur.indexeur.synchroniser(vide)
    assert cr.statut == "echec" and moteur.entrepot.stats()["documents"] == 15
    # plus de 30 % de disparitions : arrêt par prudence
    import rag_sie.indexation as ix
    ix.SUPPRESSIONS_MIN = 5
    for a in AFFAIRES[:6]:
        shutil.rmtree(racine / a["dossier"])
    cr = moteur.indexeur.synchroniser()
    assert cr.statut == "echec" and "prudence" in cr.message
    assert moteur.entrepot.stats()["documents"] == 15
    cr = moteur.indexeur.synchroniser(autoriser_suppressions_massives=True)
    ix.SUPPRESSIONS_MIN = 20
    assert cr.statut == "termine" and cr.supprimes == 9
    # verrou : pas deux synchronisations à la fois
    assert moteur.etat_synchro.prendre()
    assert moteur.indexeur.synchroniser().message == "Une synchronisation est déjà en cours."
    moteur.etat_synchro.rendre()


# --- recherche ---------------------------------------------------------------------------
def test_droits_filtres_a_la_recherche(moteur):
    q = "gestion technique du bâtiment et comptage énergétique décret tertiaire"
    assert not any(b.affaire == CONFIDENTIEL for b in moteur.recherche.chercher(q, Filtre(utilisateur=BE), k=10))
    assert moteur.recherche.chercher(q, Filtre(utilisateur=DIRECTION), k=3)[0].affaire == CONFIDENTIEL
    doc_id = moteur.recherche.chercher(q, Filtre(utilisateur=DIRECTION), k=1)[0].document_id
    assert moteur.entrepot.document(doc_id)["comptes"] == ["sie\\direction"]


def test_brouillons_ecartes_et_doublons(moteur):
    q = "présentation de l'entreprise bureau d'études intégré"
    res = moteur.recherche.chercher(q, Filtre(utilisateur=BE), k=8)
    assert all("brouillon" not in b.fichier for b in res)
    # le même paragraphe figure dans tous les mémoires : montré une seule fois, version la plus récente lisible
    pres = [b for b in res if b.texte.startswith("SIE est une entreprise")]
    assert len(pres) == 1 and pres[0].annee == 2024
    tous = moteur.recherche.chercher(q, Filtre(utilisateur=BE, valides_seulement=False), k=50)
    assert len({b.affaire for b in tous}) >= 1


def test_diversite_et_contexte(moteur):
    res = moteur.recherche.chercher("habilitations électriques et consignation, travaux en hauteur", Filtre(utilisateur=BE), k=8)
    par_affaire = {}
    for b in res:
        par_affaire[b.affaire] = par_affaire.get(b.affaire, 0) + 1
    assert max(par_affaire.values()) <= 2
    sim = moteur.recherche.affaires_similaires("SSI en site occupé avec des résidents", Filtre(utilisateur=BE), k=3)
    assert sim[0]["affaire"] == EHPAD


def test_qualite_sur_le_jeu_demo(moteur):
    r = evaluer(moteur.recherche, JEU_DEMO, k=5)
    assert r["modes"]["hybride"]["rappel@k"] >= 0.9
    assert r["modes"]["hybride"]["mrr"] >= r["modes"]["mots"]["mrr"] - 0.05


# --- rédaction ---------------------------------------------------------------------------
class FauxRedacteur:
    nom, externe = "faux", True

    def __init__(self):
        self.recu = None

    def rediger(self, consigne, question, passages):
        self.recu = passages
        vrai = " ".join(passages[0].texte.split()[:12])
        return Reponse("Nous maintenons le SSI en service. [À COMPLÉTER : effectif]",
                       [Citation(0, vrai), Citation(1, "phrase qui n'existe dans aucune archive de SIE")], cout_usd=0.012)


def test_brouillon_cite_et_journalise(moteur):
    faux = FauxRedacteur()
    d = DemandeSection("Continuité du système de sécurité incendie en site occupé", critere="Valeur technique", ponderation=40,
                       exigences=["maintenir la sécurité des résidents pendant les travaux"], activites=["SSI"], type_ouvrage="santé")
    br = rediger(d, moteur.recherche, faux, Filtre(utilisateur=BE), moteur.journal, BE.login)
    assert br.statut == "propose" and br.a_completer == 1
    assert [c.verifiee for c in br.citations] == [True, False]
    assert any("introuvable" in a for a in br.avertissements)
    assert all(p.titre.split("/")[0] != CONFIDENTIEL for p in faux.recu)       # droits respectés à l'envoi
    assert all("brouillon" not in p.titre for p in faux.recu)
    ligne = moteur.journal.lire()[-1]
    assert ligne["utilisateur"] == BE.login and ligne["passages"] == [p.ref for p in faux.recu] and ligne["cout_usd"] == 0.012
    assert "texte" not in ligne                                                   # le journal ne recopie pas les archives


def test_prix_jamais_envoyes(moteur):
    faux = FauxRedacteur()
    br = rediger(DemandeSection("Tableau général basse tension et projecteurs LED", requete="tableau général projecteurs LED prix"),
                 moteur.recherche, faux, Filtre(utilisateur=BE, types=["memoire", "prix"]), moteur.journal)
    prix = [p for p in br.passages if p["fichier"].endswith(".xlsx")]
    assert prix and not any(p["envoye"] for p in prix)
    assert not any("DPGF" in p.titre for p in faux.recu)


def test_sans_ia_les_passages_restent(moteur):
    br = rediger(DemandeSection("Éclairage de l'aire de jeu"), moteur.recherche, AucunRedacteur(), Filtre(utilisateur=BE), moteur.journal)
    assert br.statut == "passages_seuls" and br.passages and not br.texte
    assert moteur.journal.lire() == []                                            # rien n'est sorti


def test_ia_exterieure_verrouillee(monkeypatch):
    monkeypatch.delenv("SIE_LLM_EXTERNE_AUTORISE", raising=False)
    with pytest.raises(ErreurAutorisation):
        BedrockRedacteur(client=object())


def test_adaptateur_claude_citations():
    bloc = SimpleNamespace(type="text", text="Nous maintenons le SSI.", citations=[
        SimpleNamespace(document_index=0, cited_text="le nouveau SSI fonctionnent en parallèle")])
    rep = SimpleNamespace(stop_reason="end_turn", content=[bloc], usage=SimpleNamespace(input_tokens=10_000, output_tokens=1_000))
    appels = []
    client = SimpleNamespace(messages=SimpleNamespace(create=lambda **kw: appels.append(kw) or rep))
    c = _Claude(client, "anthropic.claude-sonnet-5-5", serveur_fallback=False)
    r = c.rediger("consigne", "question", [Passage("1", "titre", "texte")])
    assert r.texte == "Nous maintenons le SSI." and r.citations[0].passage == 0
    assert round(r.cout_usd, 4) == 0.033
    assert appels[0]["messages"][0]["content"][0]["citations"] == {"enabled": True}


def _faux_openai(sortie, status="completed", contenu=None):
    rep = SimpleNamespace(status=status, output_text=sortie,
                          output=[SimpleNamespace(type="message", content=contenu or [SimpleNamespace(type="output_text")])],
                          usage=SimpleNamespace(input_tokens=10_000, output_tokens=1_000,
                                                input_tokens_details=SimpleNamespace(cached_tokens=2_000)))
    appels = []
    return SimpleNamespace(responses=SimpleNamespace(create=lambda **kw: appels.append(kw) or rep)), appels


def test_adaptateur_openai(monkeypatch):
    monkeypatch.setenv("SIE_LLM_EXTERNE_AUTORISE", "oui")
    sortie = json.dumps({"texte": "Nous maintenons le SSI. [À COMPLÉTER : effectif]",
                         "citations": [{"passage": 1, "extrait": "le SSI reste en service"}, {"passage": 9, "extrait": "hors liste"}]})
    client, appels = _faux_openai(sortie)
    o = OpenAIRedacteur("gpt-6.2-sol", client=client)
    r = o.rediger("consigne", "question", [Passage("1", "affaire/memoire.docx p.2", "le SSI reste en service")])
    assert r.erreur is None and r.texte.startswith("Nous maintenons")
    assert [c.passage for c in r.citations] == [0]                             # numéro hors liste ignoré
    assert round(r.cout_usd, 4) == 0.0264                                      # 8 000 × 2 $ + 2 000 × 0,2 $ + 1 000 × 10 $
    a = appels[0]
    assert a["store"] is False and a["model"] == "gpt-6.2-sol"
    assert a["text"]["format"]["strict"] is True and "[1] affaire/memoire.docx p.2" in a["input"]


def test_adaptateur_openai_refus_et_coupure(monkeypatch):
    monkeypatch.setenv("SIE_LLM_EXTERNE_AUTORISE", "oui")
    client, _ = _faux_openai("", contenu=[SimpleNamespace(type="refusal", refusal="non")])
    assert "refusé" in OpenAIRedacteur(client=client).rediger("c", "q", [Passage("1", "t", "x")]).erreur
    client, _ = _faux_openai('{"texte": "début", "cit', status="incomplete")
    assert "interrompue" in OpenAIRedacteur(client=client).rediger("c", "q", [Passage("1", "t", "x")]).erreur
    client, _ = _faux_openai(json.dumps({"texte": "début", "citations": []}), status="incomplete")
    assert "[À COMPLÉTER : brouillon interrompu" in OpenAIRedacteur(client=client).rediger("c", "q", [Passage("1", "t", "x")]).texte


def test_openai_verrouille_et_choix_du_modele(monkeypatch):
    monkeypatch.delenv("SIE_LLM_EXTERNE_AUTORISE", raising=False)
    with pytest.raises(ErreurAutorisation):
        OpenAIRedacteur(client=object())
    monkeypatch.setenv("SIE_LLM_EXTERNE_AUTORISE", "oui")
    monkeypatch.setenv("OPENAI_API_KEY", "sk-test")
    assert redacteur("openai:gpt-6.2-astra").nom == "openai:gpt-6.2-astra"
    assert redacteur("openai").nom == "openai:gpt-6.2-sol"
    assert redacteur("aucun").nom == "aucun"


def test_periode_indexee(tmp_path, modele_archives):
    from rag_sie.config import periode
    assert periode("2022-2026") == (2022, 2026) and periode("") is None and periode("2024") == (2024, 2024)
    archives = tmp_path / "archives"
    shutil.copytree(modele_archives, archives)
    cfg = ConfigRAG(donnees=tmp_path / "donnees", archives=str(archives), droits="fichier", annees=(2022, 2026))
    m = Moteur(cfg, encodeur=EncodeurHachage(), redacteur=AucunRedacteur())
    try:
        assert m.indexeur.synchroniser().statut == "termine"
        annees = {b.annee for b in m.recherche.chercher("installation électrique", Filtre(), k=30)}
        assert annees and all(2022 <= a <= 2026 for a in annees)
    finally:
        m.fermer()


def test_comparaison_a_l_aveugle(moteur, tmp_path):
    from rag_sie.comparaison import comparer, ecrire

    class Autre(FauxRedacteur):
        nom = "autre"
    sections = [DemandeSection("Continuité du SSI en site occupé", exigences=["résidents"]),
                DemandeSection("Colonnes montantes et coordination Enedis")]
    res = comparer(sections, moteur.recherche, [FauxRedacteur(), Autre()], BE, moteur.journal, BE.login)
    assert res["moteurs"] == ["faux", "autre"]
    for ligne in res["sections"]:
        a, b = ligne["essais"]
        assert a["passages_envoyes"] == b["passages_envoyes"]                 # mêmes passages pour les deux IA
        assert {a["lettre"], b["lettre"]} == {"A", "B"}
    assert res["resume"]["faux"]["cout_total_usd"] == 0.024
    d = ecrire(res, tmp_path / "cmp")
    grille = (d / "grille_notation.md").read_text(encoding="utf-8")
    assert "Brouillon A" in grille and "faux" not in grille                   # anonyme


# --- service HTTP ------------------------------------------------------------------------
def test_service(moteur, monkeypatch):
    from fastapi.testclient import TestClient

    from rag_sie.service import creer_app
    moteur.config.jeton = "secret"
    moteur.config.groupes_admin = ["SIE\\Admin-RAG"]
    moteur._redacteur = FauxRedacteur()
    moteur.__dict__.pop("redacteur", None)
    c = TestClient(creer_app(moteur, planifier=False))
    entetes = {"Authorization": "Bearer secret", "X-SIE-Utilisateur": "SIE\\jdupont", "X-SIE-Groupes": "SIE\\BE"}
    assert c.get("/health").json() == {"statut": "ok", "version": "0.1.0"}
    assert c.get("/health", headers=entetes).json()["index"]["documents"] == 15
    assert c.post("/search", json={"requete": "colonnes montantes"}).status_code == 401
    r = c.post("/search", headers=entetes, json={"requete": "colonnes montantes Enedis", "k": 3, "elargir": True}).json()
    assert r["resultats"][0]["affaire"] == AFFAIRES[3]["dossier"] and r["resultats"][0]["section"]["texte"]
    assert r["resultats"][0]["chemin_partage"].endswith("memoire_technique_definitif.docx")
    # document d'une affaire confidentielle : invisible pour le bureau d'études
    dir_entetes = {**entetes, "X-SIE-Utilisateur": "SIE\\mdurand", "X-SIE-Groupes": "SIE\\Direction"}
    doc_id = c.post("/search", headers=dir_entetes, json={"requete": "comptage énergétique décret tertiaire", "k": 1}).json()["resultats"][0]["document_id"]
    assert c.get(f"/documents/{doc_id}", headers=dir_entetes).status_code == 200
    assert c.get(f"/documents/{doc_id}", headers=entetes).status_code == 404
    # groupes transmis tels que l'annuaire les donne (memberOf) ou accentués et encodés en %XX
    dn = {**dir_entetes, "X-SIE-Groupes": "CN=Bureau d%27%C3%A9tudes,OU=G,DC=sie,DC=local;CN=Direction,OU=G,DC=sie,DC=local"}
    assert c.get(f"/documents/{doc_id}", headers=dn).status_code == 200
    # synchronisation réservée aux profils autorisés
    assert c.post("/sync", headers=entetes).status_code == 403
    admin = {**entetes, "X-SIE-Groupes": "SIE\\BE;SIE\\Admin-RAG"}
    assert c.post("/sync", headers=admin).status_code == 202
    import time
    for _ in range(100):
        if not c.get("/sync/status", headers=admin).json()["en_cours"]:
            break
        time.sleep(0.05)
    assert c.get("/sync/status", headers=admin).json()["compte_rendu"]["statut"] == "termine"
    # groupe d'administration reconnu aussi sous sa forme annuaire (sans domaine dans la configuration)
    assert c.post("/sync", headers={**entetes, "X-SIE-Groupes": "CN=Admin-RAG,OU=G,DC=sie,DC=local"}).status_code == 202
    for _ in range(100):
        if not c.get("/sync/status", headers=admin).json()["en_cours"]:
            break
        time.sleep(0.05)
    br = c.post("/draft", headers=entetes, json={"titre": "Continuité du SSI en site occupé", "exigences": ["résidents"]}).json()
    assert br["statut"] == "propose" and br["citations"][0]["verifiee"]
    assert c.get("/journal", headers=entetes).status_code == 403
    assert len(c.get("/journal", headers=admin).json()["envois"]) == 1


def test_questions_csv_et_rapport_sans_extrait(tmp_path):
    from rag_sie.diagnostic import charger_questions

    f = tmp_path / "q.csv"
    f.write_text("question;documents_attendus;type\nExemple : x;A;\ncontinuité SSI;2017_ehpad|2018_gymnase/memoire.docx;memoire\n",
                 encoding="utf-8-sig")
    jeu = charger_questions(f)
    assert jeu == [{"question": "continuité SSI", "pertinents": ["2017_ehpad", "2018_gymnase/memoire.docx"], "types": ["memoire"]}]


# --- Améliorations après l'essai sur 10 affaires réelles (9/12/2026) ---------------------------
def test_sigles_dans_les_deux_sens(tmp_path, monkeypatch):
    from rag_sie.vocabulaire import etendre

    assert "système de sécurité incendie" in etendre("Remplacement du SSI dans une école")
    assert etendre("Remplacement du système de sécurité incendie").endswith("(SSI)")
    assert etendre("planning des travaux") == "planning des travaux"          # rien à ajouter
    assert etendre("SSI, système de sécurité incendie") == "SSI, système de sécurité incendie"  # déjà complet
    (tmp_path / "sigles.csv").write_text("# liste SIE\nTCE;tous corps d'état\n", encoding="utf-8")
    monkeypatch.setenv("SIE_RAG_SIGLES", str(tmp_path / "sigles.csv"))
    assert "tous corps d'état" in etendre("marché TCE") and "SSI" in etendre("système de sécurité incendie")


def test_fusion_ne_penalise_pas_un_premier_isole():
    from rag_sie.recherche import fusion_rrf

    mots = [(1, 9.0), (5, 8.0), (6, 7.0)] + [(i, 1.0) for i in range(10, 47)]     # 1 : premier par les mots, absent du sens
    sens = [(8, 0.9), (9, 0.8), (6, 0.7)] + [(i, 0.5) for i in range(46, 9, -1)]   # 6 : troisième des deux listes
    s = fusion_rrf([mots, sens])
    assert s[6] > s[1] > s[28]     # bien classé par les deux > premier d'une seule liste > moyen dans les deux
    assert fusion_rrf([mots]) == {i: 1 / (60 + r) for r, (i, _) in enumerate(mots, 1)}   # une seule liste : inchangé


def test_paragraphe_recopie_montre_une_fois_avec_ses_autres_dossiers():
    from rag_sie.entrepot import BlocTrouve
    from rag_sie.evaluation import _pertinent
    from rag_sie.recherche import Recherche

    def bloc(i, affaire, annee, texte, score):
        return BlocTrouve(i, i, "s", 0, 1, "", texte, f"{affaire}/memoire.docx", affaire, annee, "memoire", [], None, True, True, "", score)

    commun = "Les déchets de chantier sont triés en cinq flux sur une aire dédiée, puis évacués vers des filières agréées. " * 3
    cands = [bloc(1, "22 003 Tribunal", 2022, commun, 0.9), bloc(2, "25 015 Bibliothèque", 2025, "Autre passage.", 0.8),
             bloc(3, "26 003 Cour", 2026, commun, 0.7)]
    res = Recherche.diversifier(cands, 5, 2)
    assert [b.id for b in res] == [3, 2]                            # la copie récente, à la place de la mieux classée
    assert res[0].aussi_dans == ["22 003 Tribunal/memoire.docx"] and res[0].score == 0.9
    assert _pertinent(res[0], ["22 003 Tribunal"]) and not _pertinent(res[1], ["22 003 Tribunal"])


def test_fichier_relu_quand_l_outil_arrive(moteur, monkeypatch):
    import rag_sie.indexation as indexation

    cible = next(c for c, d in moteur.entrepot.fichiers().items() if not d.exclu and c.endswith(".docx"))
    moteur.entrepot._q("UPDATE rag_documents SET remarque = ? WHERE chemin = ?",
                       ["Pages scannées sans texte : OCR non disponible (installer Tesseract avec la langue fra).", cible]) \
        if hasattr(moteur.entrepot, "_q") and not moteur.config.postgres else pytest.skip("contrôle fait sur SQLite")
    moteur.entrepot.cx.commit()
    monkeypatch.setattr(indexation, "ocr_disponible", lambda: False)
    assert moteur.indexeur.synchroniser().relus == 0               # outil toujours absent : on ne relit pas
    monkeypatch.setattr(indexation, "ocr_disponible", lambda: True)
    cr = moteur.indexeur.synchroniser()
    assert cr.relus == 1 and cr.statut == "termine"
    assert moteur.entrepot.fichiers()[cible].remarque is None
    assert moteur.indexeur.synchroniser().relus == 0               # relu une seule fois


def test_scans_relus_seulement_si_l_ocr_lit_vraiment(monkeypatch):
    """Cas vu sur un poste : Tesseract et le français installés, mais aucune page lue. Les scans passés à côté
    sont relus quand un essai réel de l'OCR réussit, pas avant, et un scan réellement vide n'est pas relu sans fin."""
    import rag_sie.indexation as indexation
    from rag_sie.entrepot import DocumentRAG

    relire = indexation.Indexeur._a_relire
    doc = lambda chemin, remarque, ocr=False: DocumentRAG(chemin=chemin, sha256="x", taille=1, mtime=1, remarque=remarque, ocr=ocr)  # noqa: E731
    en_attente = [doc("a/scan.pdf", "OCR en échec sur 3 page(s) : Tesseract a rendu le code 1"),
                  doc("a/scan.pdf", "OCR limité aux 10 premières pages scannées (SIE_RAG_OCR_PAGES_MAX)."),
                  doc("a/scan.pdf", "aucun texte extrait")]
    monkeypatch.setattr(indexation, "ocr_disponible", lambda: True)
    monkeypatch.setattr(indexation, "essai_ocr", lambda: "ÉCHEC : Tesseract a rendu le code 1")
    assert not any(relire(d) for d in en_attente)
    monkeypatch.setattr(indexation, "essai_ocr", lambda: "OK")
    assert all(relire(d) for d in en_attente)
    assert not relire(doc("a/scan.pdf", "aucun texte extrait, même par OCR"))
    assert not relire(doc("a/scan.pdf", "OCR limité aux 10 premières pages scannées (SIE_RAG_OCR_PAGES_MAX).", ocr=True))
    assert not relire(doc("a/note.docx", "aucun texte extrait"))


def test_libreoffice_lance_sans_imprimante(monkeypatch, tmp_path):
    """Sur un poste dont l'imprimante par défaut est injoignable, Windows ouvrait une fenêtre « Attente de la
    connexion de l'imprimante » à chaque conversion : LibreOffice est lancé sans aucune imprimante."""
    import subprocess

    import rag_sie.lecture as lecture
    import sie_tender.ingestion as ingestion

    vus = []

    class Faux:
        pid = 1

        def __init__(self, commande, **kw):
            vus.append((commande, kw.get("env") or {}))

        def wait(self, timeout=None):
            return 0

    monkeypatch.setattr(subprocess, "Popen", Faux)
    monkeypatch.setattr(lecture, "_soffice", lambda: "soffice")
    monkeypatch.setattr(ingestion, "_soffice", lambda: "soffice")
    monkeypatch.setenv("SIE_RAG_DONNEES", str(tmp_path))
    source = tmp_path / "ancien.doc"
    source.write_bytes(b"x")
    assert lecture.convertir_ancien_format(source, tmp_path) is None and ingestion.convertir_ancien_format(source, tmp_path) is None
    assert len(vus) == 2
    for commande, env in vus:
        assert env.get("SAL_DISABLE_PRINTERLIST") == "1" and env.get("SAL_DISABLE_DEFAULTPRINTER") == "1"
        assert any(a.startswith("-env:UserInstallation=") for a in commande) and "--headless" in commande


def test_ancien_excel_lu_sans_libreoffice(monkeypatch, tmp_path):
    xlwt = pytest.importorskip("xlrd")  # noqa: F841
    import shutil

    import rag_sie.lecture as lecture
    import sie_tender.ingestion as ingestion

    exemple = Path(__file__).parent / "exemples" / "ancien.xls"
    if not exemple.exists():
        pytest.skip("fichier d'exemple absent")
    source = tmp_path / "prix.xls"
    shutil.copy(exemple, source)
    monkeypatch.setattr(lecture, "_soffice", lambda: None)      # LibreOffice absent : le fichier doit être lu quand même
    monkeypatch.setattr(ingestion, "_soffice", lambda: None)
    lu = lecture.lire(source)
    assert "Détecteur optique de fumée | u | 12 | 17/03/2025" in lu.pages[0][1] and lu.remarque is None
    piece = ingestion.lire_fichier(source)
    assert piece.lisible and "Câble CR1 | ml | 145.5" in piece.pages[0].texte


def test_chemins_windows_trop_longs():
    """17 PDF de l'échantillon réel n'étaient pas lus : chemin de plus de 260 caractères sous Windows."""
    from rag_sie.lecture import prefixe_long

    long_ = "C:\\Archives\\" + "a" * 250 + "\\plan.pdf"
    assert prefixe_long(long_, windows=True) == "\\\\?\\" + long_
    assert prefixe_long("\\\\nas\\archives\\" + "a" * 250, windows=True).startswith("\\\\?\\UNC\\nas\\archives\\")
    assert prefixe_long("C:\\court.pdf", windows=True) == "C:\\court.pdf"
    assert prefixe_long(long_, windows=False) == long_
    assert prefixe_long(prefixe_long(long_, windows=True), windows=True) == prefixe_long(long_, windows=True)


def test_tri_par_l_ia_par_defaut_seulement_avec_une_ia_externe(moteur, monkeypatch):
    import dataclasses

    from rag_sie.moteur import Moteur
    import rag_sie.redacteurs as redacteurs
    from rag_sie.tri import ReclasseurIA

    class Externe:
        nom, externe = "anthropic:claude-haiku-5-5", True

    class Local:
        nom, externe = "ollama:mistral", False

    def avec(red, reglage):
        m = Moteur(dataclasses.replace(moteur.config, reclasseur=reglage))
        monkeypatch.setattr(redacteurs, "redacteur_tri", lambda choix=None: red)
        return m.reclasseur, m.avertissement_tri

    r, avis = avec(Externe(), "auto")
    assert isinstance(r, ReclasseurIA) and avis == ""
    r, avis = avec(Local(), "auto")
    assert r is None and avis == ""          # par défaut, pas de tri par un modèle local (trop lent) et pas d'alerte
    r, avis = avec(redacteurs.AucunRedacteur(), "auto")
    assert r is None and avis == ""
    r, avis = avec(redacteurs.AucunRedacteur(), "ia")
    assert r is None and "aucune IA" in avis  # demandé explicitement : on le dit


def test_rapport_detaille_les_fichiers_en_erreur():
    from rag_sie.diagnostic import _erreurs_synchro

    lignes = _erreurs_synchro(["a/b/prix.xls : BadZipFile File is not a zip file", "a/c/dpgf.xls : BadZipFile File is not a zip file",
                               "a/plan.pdf : PdfiumError Failed to load document"])
    assert lignes[1].startswith("  .xls BadZipFile : 2") and "File is not a zip file" in lignes[1]
    assert lignes[2].startswith("  .pdf PdfiumError : 1") and _erreurs_synchro([]) == []


def test_rapport_controle_par_affaire(moteur, tmp_path):
    from rag_sie.diagnostic import rapport

    texte = rapport(moteur)
    assert "Contrôle par affaire" in texte and "sans mémoire lisible reconnu" in texte and "Outils de lecture" in texte


# --- Tri des passages par l'IA ---------------------------------------------------------------
class FauxTrieur:
    """IA factice : note 3 les passages dont l'en-tête ou le texte contient `mot`, 0 les autres."""
    nom, externe = "faux-tri", True

    def __init__(self, mot="", reponse=None, erreur=None):
        self.mot, self.reponse, self.erreur, self.contenus = mot, reponse, erreur, []

    def structurer(self, consigne, contenu, schema, max_tokens=8000, effort=None):
        self.contenus.append(contenu)
        if self.erreur:
            return Reponse("", erreur=self.erreur)
        if self.reponse is not None:
            return Reponse("", donnees=self.reponse, cout_usd=0.001)
        blocs = re.split(r"\n\n(?=\[\d+\] Affaire : )", contenu.split("Passages :\n\n", 1)[1])
        notes = [{"passage": i, "note": 3 if self.mot.lower() in b.lower() else 0} for i, b in enumerate(blocs, 1)]
        return Reponse("", donnees={"notes": notes}, cout_usd=0.001)


def test_tri_ia_remonte_les_passages_notes_et_respecte_les_garde_fous(moteur):
    from rag_sie.recherche import Recherche
    from rag_sie.tri import ReclasseurIA

    sans = Recherche(moteur.entrepot, moteur.encodeur, None)
    requete, filtre = "tableau général basse tension projecteurs LED prix", Filtre(utilisateur=BE, types=["memoire", "prix"])
    base = sans.chercher(requete, filtre, k=8)
    assert len({b.affaire for b in base}) >= 2
    # l'affaire la moins bien classée sans tri, parmi les passages propres à une affaire (un paragraphe recopié
    # est montré à l'IA sous le nom d'une seule des affaires qui le contiennent)
    cible = [b for b in base if b.envoyable and not b.aussi_dans][-1].affaire
    faux = FauxTrieur(mot=f"Affaire : {cible}")
    avec = Recherche(moteur.entrepot, moteur.encodeur, ReclasseurIA(faux, moteur.journal))
    res = avec.chercher(requete, filtre, k=8)
    assert res[0].affaire == cible and res[0].scores["tri_ia"] == 3      # le nom de l'affaire, vu par l'IA, décide
    envoye = faux.contenus[0]
    assert "Demande : " + requete in envoye and "Affaire : " in envoye
    assert "DPGF" not in envoye and ".xlsx" not in envoye                 # jamais de prix, même pour une simple note
    assert any(b.fichier.endswith(".xlsx") for b in res)                  # mais les prix restent dans les résultats
    ligne = moteur.journal.lire()[-1]
    assert ligne["usage"] == "tri des passages" and ligne["utilisateur"] == BE.login and "texte" not in ligne
    avec.chercher(requete, filtre, k=8)
    assert len(faux.contenus) == 1                                        # même recherche : pas de second appel payant


@pytest.mark.parametrize("panne", [{"erreur": "panne"}, {"reponse": {"notes": []}}, {"reponse": {"notes": [{"passage": 1, "note": 3}]}},
                                   {"reponse": {"autre": 1}}])
def test_tri_ia_en_panne_ne_change_rien(moteur, panne):
    from rag_sie.recherche import Recherche
    from rag_sie.tri import ReclasseurIA

    requete, filtre = "maintien du système de sécurité incendie en site occupé", Filtre(utilisateur=BE)
    base = [b.id for b in Recherche(moteur.entrepot, moteur.encodeur, None).chercher(requete, filtre, k=8)]
    tri = ReclasseurIA(FauxTrieur(**panne))
    assert [b.id for b in Recherche(moteur.entrepot, moteur.encodeur, tri).chercher(requete, filtre, k=8)] == base
    assert tri.echecs == 1


def test_passage_juge_hors_sujet_non_transmis_a_la_redaction(moteur):
    from rag_sie.recherche import Recherche
    from rag_sie.tri import ReclasseurIA

    class Tout(FauxRedacteur, FauxTrieur):
        def __init__(self):
            FauxRedacteur.__init__(self)
            FauxTrieur.__init__(self, mot="incendie")

    faux = Tout()
    rech = Recherche(moteur.entrepot, moteur.encodeur, ReclasseurIA(faux, moteur.journal))
    br = rediger(DemandeSection("Continuité du système de sécurité incendie en site occupé"), rech, faux, Filtre(utilisateur=BE),
                 moteur.journal, BE.login)
    hors_sujet = [p for p in br.passages if p.get("note_ia") == 0]
    assert hors_sujet and all(not p["envoye"] and "hors sujet" in p["motif"] for p in hors_sujet)
    assert not {str(p["bloc_id"]) for p in hors_sujet} & {p.ref for p in faux.recu}


# --- Contrôle du mémoire face aux critères ---------------------------------------------------
MEMOIRE = """Nous affectons au chantier un chargé d'affaires et un chef de chantier habilité.
Les déchets de chantier sont triés en cinq flux sur une aire dédiée, avec bordereaux de suivi.
Le planning détaillé sera fourni. [À COMPLÉTER : durée de la phase de préparation]"""


class FauxControleur:
    nom, externe = "faux-controle", True

    def __init__(self, constats, synthese="Le phasage manque."):
        self.constats, self.synthese, self.contenu = constats, synthese, None

    def structurer(self, consigne, contenu, schema, max_tokens=8000, effort=None):
        self.contenu = contenu
        return Reponse("", donnees={"constats": self.constats, "synthese": self.synthese}, cout_usd=0.02)


def test_controle_du_memoire_verifie_les_phrases_citees(moteur):
    from rag_sie.controle import Point, controler

    points = [Point("Moyens humains affectés au chantier", "sous_critere", 20), Point("Gestion des déchets", "sous_critere", 10),
              Point("Phasage en site occupé", "exigence"), Point("Démarche d'insertion", "exigence")]
    faux = FauxControleur([
        {"point": 1, "statut": "couvert", "extrait": "Nous affectons au chantier un chargé d'affaires et un chef de chantier habilité.", "commentaire": "Effectifs non chiffrés."},
        {"point": 2, "statut": "couvert", "extrait": "Les déchets sont valorisés à 90 % par une filière agréée.", "commentaire": ""},
        {"point": 3, "statut": "absent", "extrait": "", "commentaire": "Aucun phasage décrit."},
        {"point": 9, "statut": "couvert", "extrait": "hors liste", "commentaire": ""}])
    ctl = controler(MEMOIRE, points, faux, moteur.journal, BE.login, "Modernisation du SSI d'une école")
    assert [c.statut for c in ctl.constats] == ["couvert", "a_verifier", "absent", "a_verifier"]
    assert ctl.constats[0].extrait_verifie and not ctl.constats[1].extrait_verifie     # phrase inventée : pas crue sur parole
    assert "introuvable" in ctl.constats[1].commentaire and "non traité" in ctl.constats[3].commentaire
    assert ctl.a_completer == 1 and ctl.compte() == {"absent": 1, "a_verifier": 2, "partiel": 0, "couvert": 1}
    assert "[1] (sous-critère, 20 % de la note) Moyens humains" in faux.contenu and "MÉMOIRE À CONTRÔLER" in faux.contenu
    texte = ctl.texte()
    assert texte.index("[ABSENT] Phasage") < texte.index("[couvert] Moyens humains")     # les manques d'abord
    ligne = moteur.journal.lire()[-1]
    assert ligne["usage"] == "contrôle du mémoire" and ligne["points"] == 4 and "memoire" not in ligne


def test_controle_sans_points_ou_sans_memoire():
    from rag_sie.controle import Point, controler, lire_points

    assert "vide" in controler("  ", [Point("x")], FauxControleur([])).erreur
    assert "Aucun critère" in controler(MEMOIRE, [], FauxControleur([])).erreur
    pts = lire_points("Valeur technique ; 60 %\n  - Moyens humains ; 30\n  - Méthodologie ; 60\nPrix ; 40\n! Visite obligatoire\n# commentaire\n")
    assert [(p.texte, p.nature, p.poids) for p in pts] == [("Valeur technique", "critere", 60.0), ("Moyens humains", "sous_critere", 30.0),
                                                            ("Méthodologie", "sous_critere", 60.0), ("Prix", "critere", 40.0),
                                                            ("Visite obligatoire", "exigence", None)]


def test_brouillon_relu_face_aux_exigences(moteur):
    class Tout(FauxRedacteur, FauxControleur):
        def __init__(self):
            FauxRedacteur.__init__(self)
            FauxControleur.__init__(self, [{"point": 1, "statut": "couvert", "extrait": "Nous maintenons le SSI en service.", "commentaire": ""},
                                           {"point": 2, "statut": "absent", "extrait": "", "commentaire": "Rien sur les résidents."}])

    d = DemandeSection("Continuité du système de sécurité incendie en site occupé", critere="Valeur technique", ponderation=40,
                       exigences=["maintenir la sécurité des résidents pendant les travaux"], controler=True)
    br = rediger(d, moteur.recherche, Tout(), Filtre(utilisateur=BE), moteur.journal, BE.login)
    assert [c["statut"] for c in br.controle["constats"]] == ["couvert", "absent"]
    assert any("Relecture du brouillon" in a and "résidents" in a for a in br.avertissements)
    assert br.cout_usd == pytest.approx(0.052)      # sous-thèmes de recherche, brouillon, relecture


def test_service_controle(moteur):
    from fastapi.testclient import TestClient

    from rag_sie.service import creer_app

    moteur._redacteur = FauxControleur([{"point": 1, "statut": "absent", "extrait": "", "commentaire": "Rien."}])
    moteur.__dict__.pop("redacteur", None)
    moteur.config.jeton = "secret"
    client = TestClient(creer_app(moteur, planifier=False))
    r = client.post("/control", json={"memoire": MEMOIRE, "points": [{"texte": "Démarche d'insertion", "nature": "exigence"}]},
                    headers={"Authorization": "Bearer secret", "X-SIE-Utilisateur": BE.login, "X-SIE-Groupes": ";".join(BE.groupes)})
    assert r.status_code == 200 and r.json()["compte"]["absent"] == 1 and r.json()["a_completer"] == 1


# --- Réponses structurées des moteurs --------------------------------------------------------
def test_claude_structure_avec_schema_puis_sans_si_refuse(monkeypatch):
    from types import SimpleNamespace as NS

    from rag_sie.redacteurs import AnthropicRedacteur

    monkeypatch.setenv("SIE_LLM_EXTERNE_AUTORISE", "oui")
    appels = []

    class Messages:
        def create(self, **args):
            appels.append(args)
            if "format" in args["output_config"]:
                raise RuntimeError("output_config.format: schema not supported")
            return NS(stop_reason="end_turn", usage=NS(input_tokens=1000, output_tokens=100),
                      content=[NS(type="text", text='Voici : ```json\n{"notes": [{"passage": 1, "note": 2}]}\n```')])

    client = NS(messages=Messages(), beta=NS(messages=Messages()))
    r = AnthropicRedacteur("claude-haiku-5-5", client=client)
    rep = r.structurer("Note.", "contenu", {"type": "object"}, effort="low")
    assert rep.donnees == {"notes": [{"passage": 1, "note": 2}]} and rep.erreur is None and rep.cout_usd > 0
    assert "betas" not in appels[0]                                   # pas de relance côté serveur pour Haiku
    assert appels[1]["output_config"] == {"effort": "low"} and "JSON" in appels[1]["system"]
    r.structurer("Note.", "contenu", {"type": "object"})
    assert len(appels) == 3                                           # le refus du schéma est retenu : un seul appel ensuite


def test_modele_de_tri_par_defaut(monkeypatch):
    from rag_sie import redacteurs

    vus = []
    monkeypatch.setattr(redacteurs, "redacteur", lambda choix=None: vus.append(choix))
    monkeypatch.setenv("SIE_LLM", "anthropic")
    redacteurs.redacteur_tri()
    redacteurs.redacteur_tri("openai")
    redacteurs.redacteur_tri("anthropic:claude-sonnet-5-5")
    monkeypatch.setenv("SIE_LLM_MODELE_TRI", "claude-sonnet-5-5")
    redacteurs.redacteur_tri()
    assert vus == ["anthropic:claude-haiku-5-5", "openai:gpt-6-luna", "anthropic:claude-sonnet-5-5", "anthropic:claude-sonnet-5-5"]


def test_script_d_essai_du_brouillon_trie_et_relu(moteur, capsys):
    import importlib.util

    from rag_sie.tri import ReclasseurIA

    class Tout(FauxRedacteur, FauxTrieur, FauxControleur):
        def __init__(self):
            FauxRedacteur.__init__(self)
            FauxTrieur.__init__(self, mot="incendie")
            self.constats, self.synthese = [{"point": 1, "statut": "couvert", "extrait": "Nous maintenons le SSI en service.", "commentaire": ""}], "Synthèse."

        def structurer(self, consigne, contenu, schema, max_tokens=8000, effort=None):
            cible = FauxControleur if "MÉMOIRE À CONTRÔLER" in contenu else FauxTrieur
            return cible.structurer(self, consigne, contenu, schema, max_tokens, effort)

    faux = Tout()
    moteur._redacteur = faux
    moteur.__dict__["reclasseur"] = ReclasseurIA(faux, moteur.journal)
    for cle in ("redacteur", "recherche"):
        moteur.__dict__.pop(cle, None)
    chemin = Path(__file__).resolve().parents[1] / "windows" / "essai_brouillon.py"
    spec = importlib.util.spec_from_file_location("essai_brouillon", chemin)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    assert mod.main(moteur) == 0
    sortie = capsys.readouterr().out
    assert "PASSAGES TROUVÉS" in sortie and "note 3" in sortie and "BROUILLON" in sortie
    assert "RELECTURE DU BROUILLON" in sortie and "[couvert]" in sortie and "tri des passages : ia:faux" in sortie


def test_rapport_compare_la_recherche_avec_et_sans_tri(moteur, monkeypatch, tmp_path):
    from rag_sie import redacteurs
    from rag_sie.diagnostic import rapport

    jeu = tmp_path / "jeu.json"
    jeu.write_text(json.dumps(JEU_DEMO[:4], ensure_ascii=False), encoding="utf-8")
    monkeypatch.setenv("SIE_RAG_TRI_ESSAI", "faux:rapide;faux:principal")
    monkeypatch.setattr(redacteurs, "redacteur_tri", lambda choix=None: SimpleNamespace(
        nom=choix, externe=True, structurer=FauxTrieur(mot="").structurer))
    texte = rapport(moteur, str(jeu), 5)
    assert "tri rapide" in texte and "tri principal" in texte and "4 appel(s), 0 sans réponse exploitable" in texte
    entete = next(l for l in texte.splitlines() if "hybride" in l and "tri rapide" in l and "mots" in l)
    assert len(next(l for l in texte.splitlines() if l.strip().startswith("Q01")).split()) == 6 and entete


# --- recherche par élément demandé et chapitres entiers (essai à l'aveugle du 09/12/2026) ---------
def test_une_recherche_par_element_demande(moteur):
    from rag_sie.redaction import requetes_section
    assert len(requetes_section(DemandeSection("Site occupé", exigences=["résidents"]))) == 1
    assert len(requetes_section(DemandeSection("Site occupé", exigences=["a", "b"], requete="imposée"))) == 1
    d = DemandeSection("Organisation du chantier", exigences=["Continuité du SSI en site occupé", "Gestion des déchets de chantier",
                                                              "Colonnes montantes et coordination Enedis"])
    assert requetes_section(d)[1:] == [f"Organisation du chantier : {e}" for e in d.exigences]
    vues = []
    chercher = moteur.recherche.chercher
    moteur.recherche.chercher = lambda q, *a, **k: (vues.append(q), chercher(q, *a, **k))[1]
    faux = FauxRedacteur()
    br = rediger(d, moteur.recherche, faux, Filtre(utilisateur=BE), moteur.journal, BE.login)
    assert len(vues) == 4
    envoyes = [p for p in br.passages if p["envoye"]]
    assert 8 < len(envoyes) <= 14 and len(faux.recu) == len(envoyes)
    assert len({p["bloc_id"] for p in br.passages}) == len(br.passages)                     # réunis sans doublon
    assert len({p["texte"][:200] for p in envoyes}) == len(envoyes)
    assert br.citations[0].verifiee


def test_passage_envoye_avec_son_chapitre():
    from dataclasses import replace
    from rag_sie.entrepot import BlocTrouve
    from rag_sie.redaction import MAX_SECTION, _chapitre, _reunir
    b = BlocTrouve(1, 7, "3", 0, 4, "5 Chantier propre", "Nous trions les déchets à la source.", "a/memoire.pdf", "24 002", 2024, "memoire",
                   [], None, True, True, "Mémoire")
    court = "Nous trions les déchets à la source. Aucun outil pneumatique n'est utilisé sur le chantier."
    assert _chapitre(b, SimpleNamespace(section_complete=lambda x: {"titres": "5", "texte": court})).texte == court
    assert _chapitre(b, SimpleNamespace(section_complete=lambda x: {"titres": "5", "texte": "x" * (MAX_SECTION + 1)})) is None
    assert _chapitre(b, SimpleNamespace(section_complete=lambda x: None)) is None
    autre, copie = replace(b, id=2, texte="Autre paragraphe."), replace(b, id=3, affaire="24 011")
    assert [x.id for x in _reunir([[b, autre], [copie, autre]])] == [1, 2]                   # même texte dans deux affaires : une fois


def test_chapitre_transmis_une_seule_fois(tmp_path):
    """Deux passages du même chapitre : le chapitre part en entier, une seule fois, et les citations restent vérifiées."""
    from docx import Document
    dossier = tmp_path / "archives" / "24 002 Palais" / "6 Dossier de réponse" / "Offre"
    dossier.mkdir(parents=True)
    doc = Document()
    doc.add_heading("5 Charte chantier propre", 1)
    for i in range(8):
        doc.add_paragraph(f"Paragraphe {i} : nous trions les déchets de chantier à la source dans des bennes séparées. "
                          + " ".join(f"mesure{i}_{j} pour la gestion des déchets" for j in range(25)))
    doc.add_paragraph("Nous n'achetons aucun outil pneumatique, seulement des outils sur batteries.")
    doc.save(dossier / "SIE Mémoire technique.docx")
    cfg = ConfigRAG(donnees=tmp_path / "donnees", base=str(tmp_path / "donnees" / "rag.sqlite"), archives=str(tmp_path / "archives"),
                    droits="ouverts")
    m = Moteur(cfg, encodeur=EncodeurHachage(), redacteur=AucunRedacteur())
    try:
        assert m.indexeur.synchroniser().statut == "termine"
        class Faux(FauxRedacteur):
            def rediger(self, consigne, question, passages):
                self.recu = passages
                return Reponse("Nous trions les déchets.", [Citation(0, "Nous n'achetons aucun outil pneumatique")])
        faux = Faux()
        br = rediger(DemandeSection("Gestion des déchets de chantier"), m.recherche, faux, Filtre(), m.journal)
        assert len(br.passages) >= 2                                              # le chapitre est découpé en plusieurs passages
        assert len(faux.recu) == 1 and "aucun outil pneumatique" in faux.recu[0].texte and "Paragraphe 0" in faux.recu[0].texte
        assert [p.get("chapitre_entier") for p in br.passages if p["envoye"]] == [True]
        assert all(p["motif"] == "déjà transmis avec son chapitre" for p in br.passages if not p["envoye"])
        assert br.citations[0].verifiee
    finally:
        m.fermer()


def test_sous_themes_proposes_par_l_ia(moteur):
    """Titre général et rien de détaillé par l'acheteur : l'IA propose des sous-thèmes, qui ne servent qu'à chercher."""
    from rag_sie.redaction import sous_themes

    class Faux(FauxRedacteur):
        def __init__(self, donnees=None, erreur=None):
            super().__init__()
            self.donnees, self.erreur, self.demandes = donnees, erreur, []

        def structurer(self, consigne, contenu, schema, max_tokens=8000, effort=None):
            self.demandes.append(contenu)
            return Reponse("", cout_usd=0.001, erreur=self.erreur, donnees=self.donnees)

    faux = Faux({"themes": ["Tri et gestion des déchets de chantier", "  Réduction du bruit  ", ""]})
    d = DemandeSection("Démarche environnementale et sociétale", critere="Valeur technique", objet_marche="Réaménagement de bureaux")
    br = rediger(d, moteur.recherche, faux, Filtre(utilisateur=BE), moteur.journal, BE.login)
    assert br.recherches[1:] == ["Démarche environnementale et sociétale : Tri et gestion des déchets de chantier",
                                 "Démarche environnementale et sociétale : Réduction du bruit"]
    assert "Réaménagement de bureaux" in faux.demandes[0] and br.cout_usd == pytest.approx(0.013)
    assert [x["usage"] for x in moteur.journal.lire()[-2:]] == ["sous-thèmes de recherche", "brouillon"]
    assert "Tri et gestion" not in faux.recu[0].titre                             # jamais présentés à l'IA comme une source
    # l'acheteur a détaillé, ou l'IA est en panne : pas de sous-thème, la rédaction continue
    assert sous_themes(DemandeSection("Site occupé", exigences=["a", "b"]), faux) == ([], 0.0, None)
    panne = Faux(erreur="indisponible")
    br = rediger(d, moteur.recherche, panne, Filtre(utilisateur=BE), moteur.journal, BE.login)
    assert len(br.recherches) == 1 and br.statut == "propose" and any("Sous-thèmes" in x for x in br.avertissements)
    assert sous_themes(d, AucunRedacteur()) == ([], 0.0, None)


def test_numerotation_des_titres_n_est_pas_un_nombre_invente():
    from rag_sie.texte import nombres_absents
    texte = "## 1. Méthode\n### 1.2 Maintien du service\n**2.3 Déchets**\n- 3.4. Suivi\nNous prévoyons 12.5 jours et 85 dB.\n1.5 fois plus"
    assert nombres_absents(texte, ["85 dB"]) == ["12.5", "1.5"]


def test_nom_court_formats_annuaire():
    from rag_sie.droits import Utilisateur, autorise
    from rag_sie.droits import _nom_court
    assert _nom_court("SIE\\BE") == _nom_court("CN=BE,OU=Groupes,DC=sie,DC=local") == _nom_court("be@sie.local") == "be"
    assert autorise(Utilisateur("jdupont", ["CN=BE,OU=Groupes,DC=sie,DC=local"]), ["sie\\be", "be"])


def test_lecture_par_un_autre_programme(moteur):
    """Sur le serveur, la lecture complète des archives tourne dans une tâche planifiée, à côté du service :
    le service doit voir les nouveaux passages sans planter (matrice des vecteurs gardée en mémoire)."""
    if moteur.config.postgres:
        pytest.skip("SQLite seulement")
    from rag_sie.droits import Utilisateur
    f = lambda: Filtre(utilisateur=Utilisateur("SIE\\jdupont", ["SIE\\BE"]))  # noqa: E731
    assert moteur.recherche.chercher("colonnes montantes", f(), mode="sens")
    d = Path(moteur.config.archives) / "2026_affaire_ajoutee_valide"
    d.mkdir()
    (d / "memoire_definitif.txt").write_text("1 Géothermie\nNous posons une pompe à chaleur géothermique sur sondes "
                                            "verticales zorglub.\n" * 3, encoding="utf-8")
    autre = Moteur(moteur.config, encodeur=EncodeurHachage(), redacteur=AucunRedacteur())
    assert autre.indexeur.synchroniser().statut == "termine"
    autre.fermer()
    r = moteur.recherche.chercher("pompe à chaleur géothermique zorglub", f(), mode="sens")
    assert r[0].affaire == "2026_affaire_ajoutee_valide"


def test_affaires_rangees_par_annee(tmp_path):
    """Partage rangé « 2023/23 041 Lycée…/… » : l'affaire est le 2e niveau, pas l'année."""
    from rag_sie.metadonnees import affaire_de, metadonnees
    assert affaire_de("2023/23 041 Lycée Monge/6 Dossier de réponse/Offre/memoire.pdf") == "23 041 Lycée Monge"
    assert affaire_de("Affaires 2022/22 003 TJI/x.pdf") == "22 003 TJI"
    assert affaire_de("22 003 TJI/6 Dossier/x.pdf") == "22 003 TJI"
    assert affaire_de("2023/memoire.pdf") == "2023"          # fichier posé directement dans le dossier de l'année
    d = tmp_path / "2024" / "Lycée Monge" / "Offre"
    d.mkdir(parents=True)
    (tmp_path / "2024" / "Lycée Monge" / "Rejet").mkdir()
    f = d / "memoire_definitif.txt"
    f.write_text("Mémoire technique", encoding="utf-8")
    m = metadonnees(tmp_path, f, "Mémoire technique", "definitif")
    assert (m.affaire, m.annee, m.resultat) == ("Lycée Monge", 2024, "perdu")


def test_docx_cadre_de_reponse_en_tableau(tmp_path):
    """CRT : tableau sous son titre, lu à sa place ; cellule fusionnée lue une seule fois."""
    import docx
    d = docx.Document()
    d.add_heading("1 Organisation du chantier", level=1)
    d.add_paragraph("Introduction du chapitre.")
    t = d.add_table(rows=2, cols=3)
    t.cell(0, 0).merge(t.cell(0, 2)).text = "Question de l'acheteur : phasage en site occupé"
    t.cell(1, 0).text = "Réponse"
    t.cell(1, 1).text = "Nous travaillons de nuit dans les zones de soins."
    d.add_heading("2 Environnement", level=1)
    d.add_paragraph("Tri des déchets à la source.")
    f = tmp_path / "crt.docx"
    d.save(f)
    texte = "\n".join(t for _, t in lire_docx_titres(f))
    assert texte.index("# 1 Organisation") < texte.index("travaillons de nuit") < texte.index("# 2 Environnement")
    assert texte.count("phasage en site occupé") == 1
    secs = sections(lire_docx_titres(f))
    assert any("travaillons de nuit" in s.texte and s.titres == ["1 Organisation du chantier"] for s in secs)


def test_singulier_et_pluriel_meme_racine():
    """« câble » doit retrouver « câbles » (la recherche par les mots complète la racine, pas l'inverse)."""
    from rag_sie.texte import jetons
    for a, b in [("câble", "câbles"), ("incendie", "incendies"), ("électrique", "électriques"), ("poste", "postes")]:
        assert jetons(a) == jetons(b), (a, b)
