"""Rapport d'essai sans contenu d'archive, pour la mise au point à distance.

    python -m rag_sie diagnostic [--jeu questions_test.csv] [--sortie rapport_essai.txt]

Le rapport ne contient que des comptes (documents lus, illisibles, scannés, exclus, par type, par année,
par extension), les remarques de lecture regroupées, le résultat d'un appel de test à l'IA (texte
inventé, aucune archive envoyée) et les scores du jeu de questions. Aucun extrait de document.
La personne qui lance l'essai relit le rapport avant de le transmettre.
"""
from __future__ import annotations

import csv
import re
import time
from collections import Counter
from pathlib import Path

from .moteur import Moteur


def charger_questions(chemin: str | Path) -> list[dict]:
    """questions_test.csv (séparateur « ; ») : question ; documents_attendus (séparés par « | ») ; type (facultatif)."""
    p = Path(chemin)
    if p.suffix.lower() == ".json":
        from .evaluation import charger_jeu
        return charger_jeu(p)
    texte = p.read_text(encoding="utf-8-sig")
    lecteur = csv.DictReader(texte.splitlines(), delimiter=";" if texte.count(";") >= texte.count(",") else ",")
    jeu = []
    for ligne in lecteur:
        ligne = {(k or "").strip().lower(): (v or "").strip() for k, v in ligne.items()}
        q, attendus = ligne.get("question", ""), ligne.get("documents_attendus", "")
        if q and attendus and not q.lower().startswith("exemple"):
            item = {"question": q, "pertinents": [a.strip().replace("\\", "/") for a in attendus.split("|") if a.strip()]}
            if ligne.get("type"):
                item["types"] = [ligne["type"]]
            jeu.append(item)
    return jeu


def _documents(m: Moteur) -> list[tuple]:
    e = m.entrepot
    sql = "SELECT chemin, type_doc, annee, ocr, exclu, remarque, affaire FROM rag_documents"
    return list(e._lire(sql) if hasattr(e, "_lire") else e._q(sql))


def _test_ia() -> str:
    from .redacteurs import Passage, externe_autorise, redacteur

    if not externe_autorise():
        return "non testée : SIE_LLM_EXTERNE_AUTORISE n'est pas à « oui »"
    try:
        r = redacteur()
    except Exception as e:  # clé absente, bibliothèque manquante...
        return f"ÉCHEC à la création : {type(e).__name__} {str(e)[:200]}"
    if not getattr(r, "externe", False):
        return f"non testée : IA réglée sur « {r.nom} »"
    passage = Passage(ref="test", titre="essai/fictif.docx p.1 — Gestion des déchets",
                      texte="Texte inventé pour le test : les déchets de chantier sont triés en cinq flux sur une aire dédiée.")
    t = time.time()
    rep = r.rediger("Rédige une phrase de mémoire technique à partir du passage, en le citant.",
                    "Gestion des déchets de chantier", [passage])
    duree = time.time() - t
    if rep.erreur:
        return f"ÉCHEC ({r.nom}, {duree:.0f} s) : {rep.erreur[:300]}"
    return f"OK ({r.nom}, {duree:.0f} s, coût {rep.cout_usd:.4f} $, {len(rep.texte)} caractères reçus)"


def rapport(m: Moteur, jeu: str | None = None, k: int = 5) -> str:
    docs = _documents(m)
    lus = [d for d in docs if not d[4]]
    lignes = ["RAPPORT D'ESSAI DU RAG (aucun contenu de document)", "=" * 52]
    st = m.entrepot.stats()
    lignes += [f"Encodeur : {st['encodeur']} ({st['dimension']} dimensions), base : {st['moteur']}",
               f"Documents indexés : {st['documents']}  |  exclus : {st['exclus']}  |  passages : {st['blocs']}  |  affaires : {st['affaires']}",
               f"Documents scannés (OCR) : {sum(1 for d in lus if d[3])}",
               f"Documents sans texte : {sum(1 for d in lus if d[5])}", ""]
    lignes.append("Par type : " + ", ".join(f"{t or 'inconnu'} {n}" for t, n in Counter(d[1] for d in lus).most_common()))
    lignes.append("Par année : " + ", ".join(f"{a or 'inconnue'} {n}" for a, n in sorted(Counter(d[2] for d in lus).items(), key=lambda x: str(x[0]))))
    lignes.append("Par extension : " + ", ".join(f"{e} {n}" for e, n in Counter(Path(d[0]).suffix.lower() for d in docs).most_common()))
    lignes.append("Exclusions : " + (", ".join(f"{re.sub(r'[0-9]+', 'N', x)[:60]} {n}" for x, n in Counter(d[4] for d in docs if d[4]).most_common(8)) or "aucune"))
    lignes.append("Remarques de lecture : " + (", ".join(f"{re.sub(r'[0-9]+', 'N', x)[:80]} {n}" for x, n in Counter(d[5] for d in lus if d[5]).most_common(8)) or "aucune"))
    synchro = m.etat_synchro.lire()
    dernier = (synchro.get("derniers") or [{}])[-1] if isinstance(synchro.get("derniers"), list) else {}
    if dernier:
        lignes.append(f"Dernière synchronisation : {dernier.get('statut')} — {str(dernier.get('message'))[:200]}")
    lignes += ["", f"Appel de test à l'IA : {_test_ia()}", ""]
    if jeu:
        from .evaluation import evaluer, tableau
        questions = charger_questions(jeu)
        if not questions:
            lignes.append(f"Jeu de questions {jeu} : aucune ligne complète (question + documents_attendus).")
        else:
            r = evaluer(m.recherche, questions, k=k)
            lignes += ["Qualité de la recherche :", tableau(r), "",
                       "Rang du premier bon document par question (mode hybride, « - » = absent des " + str(k) + " premiers) :"]
            for i, d in enumerate(r["modes"]["hybride"]["details"], 1):
                lignes.append(f"  Q{i:02d} : {d['rang'] or '-'}")
            connus = {d[6] for d in docs} | {d[0].replace('\\', '/') for d in docs}
            manquants = sorted({p for q in questions for p in q["pertinents"]
                                if not any(c == p or c.startswith(p.rstrip('/') + '/') for c in connus)})
            if manquants:
                lignes.append(f"  Attention : {len(manquants)} document(s) attendu(s) introuvable(s) dans l'index (nom à vérifier).")
    else:
        lignes.append("Jeu de questions : non fourni (voir questions_test.csv).")
    return "\n".join(lignes)
