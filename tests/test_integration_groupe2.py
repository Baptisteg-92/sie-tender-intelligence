"""Le client à copier dans l'application du groupe 2 parle bien au service rag_sie (archives fictives)."""
import importlib.util
from pathlib import Path

import pytest

pytest.importorskip("fastapi")
from fastapi.testclient import TestClient  # noqa: E402

from rag_sie.config import ConfigRAG  # noqa: E402
from rag_sie.demo import generer  # noqa: E402
from rag_sie.encodeurs import EncodeurHachage  # noqa: E402
from rag_sie.moteur import Moteur  # noqa: E402
from rag_sie.redacteurs import AucunRedacteur  # noqa: E402
from rag_sie.service import creer_app  # noqa: E402

RACINE = Path(__file__).resolve().parents[1]
_spec = importlib.util.spec_from_file_location("client_rag", RACINE / "integration_groupe2" / "client_rag.py")
client_rag = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(client_rag)


@pytest.fixture(scope="module")
def client(tmp_path_factory):
    t = tmp_path_factory.mktemp("g2")
    cfg = ConfigRAG(donnees=t / "d", base=str(t / "d" / "rag.sqlite"), archives=str(generer(t / "archives")), droits="fichier")
    cfg.jeton, cfg.groupes_admin = "secret", ["SIE\\Admin-RAG"]
    m = Moteur(cfg, encodeur=EncodeurHachage(), redacteur=AucunRedacteur())
    assert m.indexeur.synchroniser().statut == "termine"
    yield client_rag.ClientRAG("http://rag", "secret", client=TestClient(creer_app(m, planifier=False)))
    m.fermer()


def test_passages_au_format_de_redaction_ia(client):
    ex = client.chercher("colonnes montantes Enedis", "SIE\\jdupont", ["SIE\\BE"], k=3)
    assert ex and ex[0]["origine"] == "archive"
    for e in ex:   # clés lues par redaction_ia.construire_demande / rediger du groupe 2
        assert e["texte"] and e["source"].endswith((".docx", ".pdf", ".txt")) and "page" in e and "score" in e
    assert "colonnes montantes" in ex[0]["texte"]


def test_recherche_historique_meme_forme_que_server_py(client):
    r = client.recherche_historique("colonnes montantes", "SIE\\jdupont", ["SIE\\BE"])
    assert {"filename", "consultation", "page", "excerpt", "score", "document_id"} <= set(r["results"][0])


def test_option_b_brouillon_de_notre_moteur(client):
    br = client.rediger_section("Continuité du SSI en site occupé", "SIE\\jdupont", ["SIE\\BE"], exigences=["résidents"])
    assert br["statut"] == "passages_seuls" and br["passages"]   # pas d'IA dans le test : passages seuls


def test_droits_et_erreurs(client):
    assert client.statut("SIE\\jdupont", ["SIE\\BE"])["index"]["documents"] > 0
    with pytest.raises(client_rag.ErreurRAG, match="403"):
        client.synchroniser("SIE\\jdupont", ["SIE\\BE"])
    mauvais = client_rag.ClientRAG("http://rag", "faux", client=client._client)
    with pytest.raises(client_rag.ErreurRAG, match="401"):
        mauvais.chercher("colonnes", "SIE\\jdupont")
    assert client_rag.ClientRAG("http://127.0.0.1:9", delai=0.5).statut()["joignable"] is False


def test_sans_configuration(monkeypatch):
    monkeypatch.delenv("SIE_RAG_URL", raising=False)
    assert client_rag.ClientRAG.depuis_environnement() is None


def test_groupes_accentues_et_format_annuaire(client):
    # memberOf renvoie des noms distingués, parfois accentués : ni plantage côté client, ni passages perdus
    groupes = ["CN=Bureau d'études,OU=Groupes,DC=sie,DC=local", "CN=BE,OU=Groupes,DC=sie,DC=local"]
    assert client.chercher("colonnes montantes Enedis", "jérôme.dupont", groupes, k=3)


def test_ponderation_saisie_en_texte():
    assert client_rag._nombre("40 %") == 40.0 and client_rag._nombre("12,5 pts") == 12.5
    assert client_rag._nombre(30) == 30.0 and client_rag._nombre("") is None and client_rag._nombre(None) is None
