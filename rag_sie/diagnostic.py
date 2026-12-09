"""Rapport d'essai sans contenu d'archive, pour la mise au point à distance.

    python -m rag_sie diagnostic [--jeu questions_test.csv] [--sortie rapport_essai.txt]

Le rapport ne contient que des comptes (documents lus, illisibles, scannés, exclus, par type, par année,
par extension), les remarques de lecture regroupées, le résultat d'un appel de test à l'IA (texte
inventé, aucune archive envoyée), les scores du jeu de questions et un contrôle par affaire (noms de dossiers
et motifs de noms de fichiers uniquement). Aucun extrait de document.
La personne qui lance l'essai relit le rapport avant de le transmettre.
"""
from __future__ import annotations

import csv
import os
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


def _erreurs_synchro(erreurs: list[str]) -> list[str]:
    """Fichiers en erreur à la dernière synchronisation, regroupés par extension et type d'erreur, avec un exemple
    de message par groupe (le message vient du programme, pas du contenu du document)."""
    groupes: dict[tuple[str, str], list[str]] = {}
    for e in erreurs:
        chemin, _, reste = e.partition(" : ")
        mots = reste.split(None, 1)
        groupes.setdefault((Path(chemin).suffix.lower() or "?", mots[0] if mots else "?"), []).append(mots[1] if len(mots) > 1 else "")
    if not groupes:
        return []
    lignes = ["Fichiers en erreur à la dernière synchronisation :"]
    for (ext, genre), messages in sorted(groupes.items(), key=lambda x: -len(x[1])):
        lignes.append(f"  {ext} {genre} : {len(messages)}" + (f"  (exemple : {messages[0][:120]})" if messages[0] else ""))
    return lignes


def _controle_affaires(docs: list[tuple]) -> list[str]:
    """Ce qui échappe aux règles de classement : sert à repérer, sur de nouvelles archives, les rangements
    que l'outil ne reconnaît pas (pas de mémoire trouvé, année inconnue, beaucoup de fichiers « autre »)."""
    lus = [d for d in docs if not d[4]]
    par_affaire: dict[str, list[tuple]] = {}
    for d in lus:
        par_affaire.setdefault(d[6] or "(sans dossier)", []).append(d)
    sans_memoire = sorted(a for a, ds in par_affaire.items() if not any(d[1] == "memoire" and not d[5] for d in ds))
    memoire_illisible = sorted(a for a, ds in par_affaire.items()
                               if a in sans_memoire and any(d[1] == "memoire" for d in ds))
    sans_annee = sorted(a for a, ds in par_affaire.items() if all(d[2] is None for d in ds))
    autres = [d for d in lus if d[1] == "autre"]
    lignes = ["Contrôle par affaire (à regarder en premier sur de nouvelles archives) :",
              f"  Affaires : {len(par_affaire)}  |  sans mémoire lisible reconnu : {len(sans_memoire)}  |  sans année : {len(sans_annee)}"]
    for titre, noms in (("sans mémoire lisible reconnu", sans_memoire), ("  dont mémoire trouvé mais illisible (scan, ancien format)", memoire_illisible),
                        ("sans année", sans_annee)):
        if noms:
            lignes.append(f"  {titre} : " + " ; ".join(n[:50] for n in noms[:15]) + (" ; …" if len(noms) > 15 else ""))
    if lus:
        lignes.append(f"  Fichiers classés « autre » : {len(autres)} sur {len(lus)} ({100 * len(autres) // len(lus)} %)")
    motifs = Counter(re.sub(r"[0-9]+", "N", re.sub(r"\.[a-z0-9]+$", "", Path(d[0]).name.lower()))[:40] for d in autres)
    if motifs:
        lignes.append("  Noms les plus fréquents parmi « autre » : " + ", ".join(f"{m} ({n})" for m, n in motifs.most_common(10)))
    return lignes


def _essais_tri(m: Moteur, questions: list[dict], k: int) -> list[tuple[str, dict, str]]:
    """Recherche hybride suivie du tri par l'IA, pour chaque IA de SIE_RAG_TRI_ESSAI (« moteur:modèle » séparés
    par « ; ») ou, à défaut, pour l'IA de tri configurée si SIE_RAG_RECLASSEUR=ia. Renvoie (nom, scores, bilan)."""
    from .evaluation import evaluer
    from .recherche import Recherche
    from .redacteurs import redacteur_tri
    from .tri import ReclasseurIA

    choix = [x.strip() for x in os.getenv("SIE_RAG_TRI_ESSAI", "").split(";") if x.strip()]
    if not choix and (m.config.reclasseur.lower() == "ia" or (m.config.reclasseur.lower() == "auto" and m.reclasseur is not None)):
        choix = [""]
    out = []
    for c in choix:
        try:
            red = redacteur_tri(c or None)
        except Exception as e:
            out.append((f"tri IA {c}".strip(), {"rappel@k": 0.0, "mrr": 0.0, "details": [{"rang": None} for _ in questions]},
                        f"ÉCHEC à la création : {type(e).__name__} {str(e)[:200]}"))
            continue
        if red.nom == "aucun":
            continue
        tri = ReclasseurIA(red, m.journal)
        res = evaluer(Recherche(m.entrepot, m.encodeur, tri), questions, k=k, modes=("hybride",))["modes"]["hybride"]
        out.append((f"tri {red.nom.split(':')[-1]}", res, tri.bilan()))
    return out


def rapport(m: Moteur, jeu: str | None = None, k: int = 5) -> str:
    docs = _documents(m)
    lus = [d for d in docs if not d[4]]
    lignes = ["RAPPORT D'ESSAI DU RAG (aucun contenu de document)", "=" * 52]
    st = m.entrepot.stats()
    lignes += [f"Encodeur : {st['encodeur']} ({st['dimension']} dimensions), base : {st['moteur']}",
               f"Documents indexés : {st['documents']}  |  exclus : {st['exclus']}  |  passages : {st['blocs']}  |  affaires : {st['affaires']}",
               f"Documents scannés (OCR) : {sum(1 for d in lus if d[3])}",
               f"Documents avec une remarque de lecture (détail plus bas) : {sum(1 for d in lus if d[5])}", ""]
    lignes.append("Par type : " + ", ".join(f"{t or 'inconnu'} {n}" for t, n in Counter(d[1] for d in lus).most_common()))
    lignes.append("Par année : " + ", ".join(f"{a or 'inconnue'} {n}" for a, n in sorted(Counter(d[2] for d in lus).items(), key=lambda x: str(x[0]))))
    lignes.append("Par extension : " + ", ".join(f"{e} {n}" for e, n in Counter(Path(d[0]).suffix.lower() for d in docs).most_common()))
    lignes.append("Exclusions : " + (", ".join(f"{re.sub(r'[0-9]+', 'N', x)[:60]} {n}" for x, n in Counter(d[4] for d in docs if d[4]).most_common(8)) or "aucune"))
    lignes.append("Remarques de lecture : " + (", ".join(f"{re.sub(r'[0-9]+', 'N', x)[:80]} {n}" for x, n in Counter(d[5] for d in lus if d[5]).most_common(8)) or "aucune"))
    from .lecture import conversion_disponible
    from .pdf import essai_ocr, ocr_disponible
    lignes.append(f"Outils de lecture : OCR en français {'installé, essai sur une image : ' + essai_ocr() if ocr_disponible() else 'ABSENT'}, "
                  f"LibreOffice {'disponible' if conversion_disponible() else 'ABSENT'}")
    synchro = m.etat_synchro.lire()
    cr = synchro.get("compte_rendu") or {}
    if cr:
        lignes.append(f"Dernière synchronisation : {cr.get('statut')} — {str(cr.get('message'))[:300]}")
        lignes += _erreurs_synchro(cr.get("erreurs") or [])
    lignes += [""] + _controle_affaires(docs)
    lignes += ["", f"Appel de test à l'IA : {_test_ia()}", ""]
    if jeu:
        from .evaluation import evaluer, tableau
        questions = charger_questions(jeu)
        if not questions:
            lignes.append(f"Jeu de questions {jeu} : aucune ligne complète (question + documents_attendus).")
        else:
            from .recherche import Recherche
            r = evaluer(Recherche(m.entrepot, m.encodeur, None), questions, k=k)   # sans tri : la base de comparaison
            tris = _essais_tri(m, questions, k)
            for nom, res, _ in tris:
                r["modes"][nom] = res
            lignes += ["Qualité de la recherche :", tableau(r), ""]
            for nom, _, bilan in tris:
                lignes.append(f"  {nom} : {bilan}")
            colonnes = ["mots", "sens", "hybride"] + [nom for nom, _, _ in tris]
            lignes += [f"Rang du premier bon document par question (« - » = absent des {k} premiers). Un bon document compte",
                       "aussi quand son paragraphe est montré depuis une affaire plus récente qui le reprend mot pour mot.",
                       f"  {'':4s} " + " ".join(f"{c[:22]:>{max(8, len(c[:22]))}s}" for c in colonnes)]
            modes = r["modes"]
            for i in range(len(questions)):
                rang = lambda mode: str(modes[mode]["details"][i]["rang"] or "-")  # noqa: E731
                lignes.append(f"  Q{i + 1:02d}  " + " ".join(f"{rang(c):>{max(8, len(c[:22]))}s}" for c in colonnes))
            connus = {d[6] for d in docs} | {d[0].replace('\\', '/') for d in docs}
            manquants = sorted({p for q in questions for p in q["pertinents"]
                                if not any(c == p or c.startswith(p.rstrip('/') + '/') for c in connus)})
            if manquants:
                lignes.append(f"  Attention : {len(manquants)} document(s) attendu(s) introuvable(s) dans l'index (nom à vérifier).")
    else:
        lignes.append("Jeu de questions : non fourni (voir questions_test.csv).")
    return "\n".join(lignes)
