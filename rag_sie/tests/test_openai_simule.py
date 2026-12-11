"""Chemin complet « application du groupe 2 -> service -> OpenAI », avec un faux client OpenAI qui imite la forme
des réponses de l'API Responses (output_text, status, usage, output[].content[].type). Sert à vérifier, sans clé ni
dépense, ce que voit l'utilisateur quand l'API répond bien, coupe sa réponse, refuse, tombe en panne ou est lente,
et que plusieurs utilisateurs simultanés ne se gênent pas."""
from __future__ import annotations

import json
import random
import re
import shutil
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace

import pytest

pytest.importorskip("fastapi")
from fastapi.testclient import TestClient  # noqa: E402

from rag_sie.config import ConfigRAG  # noqa: E402
from rag_sie.demo import generer  # noqa: E402
from rag_sie.encodeurs import EncodeurHachage  # noqa: E402
from rag_sie.moteur import Moteur  # noqa: E402
from rag_sie.redacteurs import OpenAIRedacteur  # noqa: E402
from rag_sie.service import creer_app  # noqa: E402
from rag_sie.tri import ReclasseurIA  # noqa: E402


def _rep(texte: str, status: str = "completed", refus: bool = False):
    contenu = [SimpleNamespace(type="refusal", refusal="non")] if refus else [SimpleNamespace(type="output_text", text=texte)]
    return SimpleNamespace(output_text="" if refus else texte, status=status, output=[SimpleNamespace(type="message", content=contenu)],
                           usage=SimpleNamespace(input_tokens=12000, output_tokens=1500,
                                                 input_tokens_details=SimpleNamespace(cached_tokens=2000)))


class FauxOpenAI:
    """client.responses.create(...) : comportement choisi par self.mode."""

    def __init__(self, mode: str = "ok", delai: float = 0.0):
        self.mode, self.delai, self.appels = mode, delai, []
        self._verrou = threading.Lock()
        self.responses = SimpleNamespace(create=self._create)

    def _create(self, **kw):
        with self._verrou:
            self.appels.append(kw)
        if self.delai:
            time.sleep(random.uniform(0, self.delai))
        nom = kw["text"]["format"]["name"]
        if self.mode == "panne":
            raise RuntimeError("Error code: 429 - Rate limit reached for gpt-6.2-sol")
        if self.mode == "refus":
            return _rep("", refus=True)
        if nom == "brouillon":
            # premier passage envoyé, recopié mot pour mot : la citation doit être vérifiée
            premier = re.search(r"\n\[1\] [^\n]*\n(.+)", kw["input"]).group(1)
            extrait = " ".join(premier.split()[:12])
            obj = {"texte": "Nous maintenons le SSI en service pendant les travaux. [À COMPLÉTER : effectif]",
                   "citations": [{"passage": 1, "extrait": extrait}, {"passage": 99, "extrait": "hors liste"}]}
            texte = json.dumps(obj, ensure_ascii=False)
            if self.mode == "coupe":
                return _rep(texte[: len(texte) // 2], status="incomplete")
            return _rep(texte)
        if nom == "reponse":
            if "notes" in json.dumps(kw["text"]["format"]["schema"]):
                n = len(re.findall(r"^\[\d+\] Affaire", kw["input"], re.M))
                return _rep(json.dumps({"notes": [{"passage": i, "note": 3 if i == 1 else 1} for i in range(1, n + 1)]}))
            if "themes" in json.dumps(kw["text"]["format"]["schema"]):
                return _rep(json.dumps({"themes": ["tri des déchets", "réduction du bruit"]}, ensure_ascii=False))
            pts = len(re.findall(r"^\[\d+\] \(", kw["input"], re.M))
            return _rep(json.dumps({"constats": [{"point": i, "statut": "absent", "extrait": "", "commentaire": "rien"}
                                                 for i in range(1, pts + 1)], "synthese": "à reprendre"}, ensure_ascii=False))
        raise AssertionError(nom)


@pytest.fixture(scope="module")
def archives(tmp_path_factory):
    return generer(tmp_path_factory.mktemp("oa") / "archives")


def _service(tmp_path, archives, mode="ok", delai=0.0, tri=True):
    a = tmp_path / "archives"
    shutil.copytree(archives, a)
    cfg = ConfigRAG(donnees=tmp_path / "d", base=str(tmp_path / "d" / "rag.sqlite"), archives=str(a), droits="fichier",
                    reclasseur="aucun")
    cfg.jeton = "j"
    client = FauxOpenAI(mode, delai)
    m = Moteur(cfg, encodeur=EncodeurHachage(), redacteur=OpenAIRedacteur("gpt-6.2-sol", client=client))
    assert m.indexeur.synchroniser().statut == "termine"
    if tri:
        m.__dict__["reclasseur"] = ReclasseurIA(OpenAIRedacteur("gpt-6-luna", client=client), m.journal)
    return m, client, TestClient(creer_app(m, planifier=False))


@pytest.fixture(autouse=True)
def _autorise(monkeypatch):
    monkeypatch.setenv("SIE_LLM_EXTERNE_AUTORISE", "oui")


H = {"Authorization": "Bearer j", "X-SIE-Utilisateur": "SIE\\jdupont", "X-SIE-Groupes": "SIE\\BE"}
DEMANDE = {"titre": "Continuité du système de sécurité incendie en site occupé", "critere": "Valeur technique",
           "ponderation": 40, "exigences": ["maintenir la sécurité des résidents", "limiter les coupures"], "controler": True}


def test_brouillon_complet(tmp_path, archives):
    m, client, c = _service(tmp_path, archives)
    br = c.post("/draft", headers=H, json=DEMANDE).json()
    assert br["statut"] == "propose", br
    assert [x["verifiee"] for x in br["citations"]] == [True]          # la citation hors liste (99) est écartée
    assert br["a_completer"] == 1 and br["controle"]["constats"]
    assert br["cout_usd"] > 0
    envoi = next(a for a in client.appels if a["text"]["format"]["name"] == "brouillon")
    assert envoi["store"] is False and envoi["text"]["format"]["strict"] is True
    usages = [x["usage"] for x in m.journal.lire()]
    assert "brouillon" in usages and "tri des passages" in usages and "contrôle du mémoire" in usages


@pytest.mark.parametrize("mode,attendu", [("coupe", "interrompue"), ("panne", "429"), ("refus", "refusé")])
def test_pannes_de_l_api(tmp_path, archives, mode, attendu):
    """Réponse coupée, quota dépassé, refus : message clair, pas d'erreur 500, envoi journalisé ; la recherche marche."""
    m, client, c = _service(tmp_path, archives, mode)
    r = c.post("/draft", headers=H, json=DEMANDE)
    assert r.status_code == 200
    br = r.json()
    assert br["statut"] == "erreur" and attendu in br["erreur"], br
    assert br["passages"]                                               # les passages restent proposés
    assert any(x["usage"] == "brouillon" and x["erreur"] for x in m.journal.lire())
    # le tri par l'IA en panne ne bloque pas la recherche : classement sans tri
    res = c.post("/search", headers=H, json={"requete": "colonnes montantes Enedis", "k": 3}).json()["resultats"]
    assert res and "colonnes montantes" in res[0]["texte"]


def test_dix_utilisateurs_en_meme_temps(tmp_path, archives):
    m, client, c = _service(tmp_path, archives, delai=0.05)
    demandes = [dict(DEMANDE, titre=t) for t in ["Gestion des déchets de chantier", "Continuité du SSI en site occupé",
                                                 "Colonnes montantes et branchements Enedis", "Planning et phasage"]]

    def un(i):
        if i % 3 == 0:
            return c.post("/search", headers=H, json={"requete": "éclairage LED détection", "k": 5}).status_code, None
        r = c.post("/draft", headers=H, json=demandes[i % 4])
        return r.status_code, r.json().get("statut")

    with ThreadPoolExecutor(10) as ex:
        resultats = list(ex.map(un, range(40)))
    assert all(code == 200 for code, _ in resultats)
    assert all(s in (None, "propose") for _, s in resultats), resultats
    lignes = m.journal.lire(10_000)
    assert len(lignes) == len(client.appels)                            # une ligne de journal par appel, aucune perdue
