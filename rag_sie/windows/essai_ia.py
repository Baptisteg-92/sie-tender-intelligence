"""Essai réel de l'IA en second lecteur du dossier de consultation et en contrôleur du mémoire.

    python essai_ia.py --dce <dossier> --archives <dossier> --sortie <dossier> [--affaires "23 052;25 013"]

--dce       un sous-dossier par affaire, qui contient les pièces du dossier de consultation ;
--archives  les mêmes affaires avec leur dossier de réponse (pour retrouver le mémoire remis) ;
--sortie    où écrire les résultats.

Pour chaque affaire :
1. le dossier est analysé deux fois, par les règles seules puis avec la lecture de l'IA, et les deux résultats
   sont mis côte à côte dans lecture_<affaire>.txt ;
2. si le mémoire remis à l'époque est retrouvé, l'IA le relit face aux critères de l'acheteur :
   controle_memoire_<affaire>.txt.
Chaque étape écrit son fichier dès qu'elle est finie ; une erreur est écrite dans le fichier et n'arrête pas la suite.
Tout ce qui est envoyé à l'IA : les pages des pièces de la consultation (jamais les bordereaux de prix ni les plans),
et le texte du mémoire pour le contrôle.
"""
from __future__ import annotations

import argparse
import re
import sys
import time
import traceback
from pathlib import Path

RACINE = Path(__file__).resolve().parents[2]
if str(RACINE) not in sys.path:
    sys.path.insert(0, str(RACINE))

_NOM_MEMOIRE = re.compile(r"m[ée]moire|\bCRT\b|cadre[\s_-]*(?:de[\s_-]*)?r[ée]ponse|note[\s_-]*m[ée]thodologique", re.I)


def _court(v, n=110) -> str:
    v = re.sub(r"\s+", " ", str(v or "")).strip()
    return (v[:n] + "…") if len(v) > n else (v or "—")


def _criteres(criteres, niveau=0) -> list[str]:
    out = []
    for c in criteres:
        poids = f" : {c.ponderation:g}" if c.ponderation is not None else ""
        out.append("  " * (niveau + 1) + f"{_court(c.intitule, 120)}{poids}" + (" [à vérifier]" if c.statut.value == "a_verifier" and not niveau else ""))
        out += _criteres(c.sous_criteres, niveau + 1)
    return out


def comparer(nom: str, regles, avec_ia, duree_regles: float, duree_ia: float) -> str:
    """Les deux analyses côte à côte. `regles` et `avec_ia` sont des Consultation."""
    L = [f"AFFAIRE : {nom}", "=" * 78,
         f"Pièces lues : {sum(1 for p in regles.pieces if p.lisible)} sur {len(regles.pieces)}  |  règles seules : {duree_regles:.0f} s  |  "
         f"avec l'IA : {duree_ia:.0f} s"]
    b = avec_ia.lecture_ia or {}
    if b.get("erreur"):
        L.append(f"LECTURE PAR L'IA IMPOSSIBLE ({b.get('moteur')}) : {b['erreur']}")
    else:
        L.append(f"IA : {b.get('moteur')}  |  {b.get('pages_envoyees')} pages envoyées ({b.get('caracteres')} caractères)  |  coût {b.get('cout_usd', 0):.3f} $")
        L.append(f"Bilan : {len(b.get('confirmes', []))} confirmé(s), {len(b.get('completes', []))} complété(s), "
                 f"{len(b.get('corriges', []))} désaccord(s), {len(b.get('ecartes', []))} écarté(s) faute de citation exacte")
        if b.get("ecartes"):
            L.append("Écartés : " + " ; ".join(b["ecartes"][:20]))
        if b.get("non_envoyees"):
            L.append("Pièces non lues en entier par l'IA (plafond d'envoi) : " + " ; ".join(b["non_envoyees"][:20]))
    L += ["", "FICHE DE RENSEIGNEMENT", f"  {'rubrique':22s} | {'règles seules':45s} | avec l'IA"]
    marque = {"confirme": "= confirmé", "complete": "+ complété", "corrige": "≠ désaccord"}
    r0, r1 = regles.fiche.champs(), avec_ia.fiche.champs()
    for k in r1:
        if not (r0[k].valeur or r1[k].valeur):
            continue
        src = f" [{r1[k].source.fichier[-28:]} p.{r1[k].source.page}]" if r1[k].source else ""
        L.append(f"  {k:22s} | {_court(r0[k].valeur, 45):45s} | {_court(r1[k].valeur, 90)}{src}  {marque.get(r1[k].lecture_ia or '', '')}")
    vides = [k for k in r1 if not r1[k].valeur]
    L.append(f"  Rubriques restées vides : {', '.join(vides) or 'aucune'}")
    L += ["", "LOTS", "  règles : " + (" ; ".join(f"{l.numero} {_court(l.intitule, 60)}" for l in regles.lots) or "—"),
          "  avec IA : " + (" ; ".join(f"{l.numero} {_court(l.intitule, 60)}" for l in avec_ia.lots) or "—")]
    L += ["", "CRITÈRES DE NOTATION", "  règles seules :"] + (_criteres(regles.criteres) or ["    (aucun trouvé)"])
    L += ["  avec l'IA :"] + (_criteres(avec_ia.criteres) or ["    (aucun trouvé)"])
    L += ["", f"PIÈCES À REMETTRE : {len(regles.pieces_a_fournir)} par les règles, {len(avec_ia.pieces_a_fournir)} avec l'IA"]
    L += [f"  + [{p.etape}] {_court(p.intitule, 120)}" for p in avec_ia.pieces_a_fournir if p.methode == "llm"]
    vig = [e for e in avec_ia.exigences if e.methode == "llm"]
    L += ["", f"POINTS DE VIGILANCE RELEVÉS PAR L'IA : {len(vig)}  (les règles seules listent {len(regles.exigences)} phrases)"]
    L += [f"  [{e.categorie.value}] {_court(e.resume or e.texte, 160)}  ({e.source.fichier[-28:]} p.{e.source.page})" for e in vig]
    cadre = lambda c: c.cadre_reponse.fichier if c.cadre_reponse else "aucun"  # noqa: E731
    L += ["", f"PLAN IMPOSÉ POUR LE MÉMOIRE : règles : {cadre(regles)}  |  avec l'IA : {cadre(avec_ia)}",
          f"  Trame proposée ({len(avec_ia.trame_memoire)} sections) : " + " ; ".join(_court(s.titre.split(" | ")[-1], 60) for s in avec_ia.trame_memoire[:12])]
    if b.get("remarques"):
        L += ["", "REMARQUES DE L'IA"] + [f"  - {_court(r, 300)}" for r in b["remarques"]]
    return "\n".join(L)


def essai_lecture(nom: str, dce: Path, llm):
    from sie_tender.llm import AucunLLM
    from sie_tender.pipeline import analyser_dce

    t = time.time()
    regles = analyser_dce(dce, None, AucunLLM())
    d0 = time.time() - t
    t = time.time()
    avec_ia = analyser_dce(dce, None, llm)
    return comparer(nom, regles, avec_ia, d0, time.time() - t), avec_ia


def trouver_memoire(affaire: Path) -> tuple[Path, str] | None:
    """Le mémoire remis : fichier du dossier de réponse dont le nom l'annonce, le plus long une fois lu."""
    from rag_sie.lecture import lire

    meilleur = None
    for f in sorted(affaire.rglob("*")):
        if not f.is_file() or f.suffix.lower() not in (".pdf", ".docx", ".doc", ".odt") or not _NOM_MEMOIRE.search(re.sub(r"[_\-]+", " ", f.stem)):
            continue
        if re.search(r"dce|cctp|\brc\b", str(f.relative_to(affaire).parent), re.I):
            continue
        try:
            texte = "\n\n".join(t for _, t in lire(f).pages)
        except Exception:
            continue
        if len(texte) > 1500 and (meilleur is None or len(texte) > len(meilleur[1])):
            meilleur = (f, texte)
    return meilleur


def points_a_controler(c, max_vigilances: int = 8):
    """Critères, sous-critères et éléments d'appréciation (hors prix), puis les vigilances qui touchent le mémoire."""
    from rag_sie.controle import Point

    points = []

    def ajouter(criteres, niveau):
        for cr in criteres:
            if niveau == 0 and re.search(r"\bprix\b|financi", cr.intitule, re.I):
                continue
            points.append(Point(cr.intitule, "critere" if niveau == 0 else "sous_critere", cr.ponderation, cr.id))
            ajouter(cr.sous_criteres, niveau + 1)

    ajouter(c.criteres, 0)
    utiles = [e for e in c.exigences if e.methode == "llm" and e.categorie.value in ("site_occupe", "RSE", "planning", "technique")]
    points += [Point(e.resume or e.texte, "exigence", None, e.id) for e in utiles[:max_vigilances]]
    return points


def essai_controle(nom: str, c, memoire: tuple[Path, str], redacteur, journal=None) -> str:
    from rag_sie.controle import controler

    fichier, texte = memoire
    points = points_a_controler(c)
    t = time.time()
    ctl = controler(texte, points, redacteur, journal, "essai", c.fiche.objet.valeur or c.fiche.intitule.valeur or "")
    entete = [f"AFFAIRE : {nom}", "=" * 78, f"Mémoire relu : {fichier.name} ({len(texte)} caractères)",
              f"Points contrôlés : {len(points)} (critères et sous-critères de l'acheteur lus par l'IA, puis points de vigilance)",
              f"Durée : {time.time() - t:.0f} s  |  coût {ctl.cout_usd:.3f} $", ""]
    return "\n".join(entete) + ctl.texte()


def _sous_dossier(racine: Path, nom: str, motif: str) -> Path | None:
    affaire = racine / nom
    if not affaire.is_dir():
        return None
    return next((d for d in sorted(affaire.iterdir()) if d.is_dir() and re.search(motif, d.name, re.I)), affaire)


def main(argv=None, llm=None, redacteur=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dce", required=True)
    ap.add_argument("--archives", default="")
    ap.add_argument("--sortie", required=True)
    ap.add_argument("--affaires", default="", help="morceaux de noms d'affaires séparés par « ; » (défaut : toutes)")
    args = ap.parse_args(argv)
    sortie = Path(args.sortie)
    sortie.mkdir(parents=True, exist_ok=True)
    suivi = sortie / "essai_ia_suivi.txt"

    def note(msg: str) -> None:
        print(msg, flush=True)
        with suivi.open("a", encoding="utf-8") as f:
            f.write(f"{time.strftime('%H:%M:%S')} {msg}\n")

    suivi.write_text("", encoding="utf-8")
    try:
        if llm is None:
            from sie_tender.llm import client
            llm = client()
        if redacteur is None:
            from rag_sie.redacteurs import redacteur as choisir
            redacteur = choisir()
    except Exception:
        note("Création de l'IA impossible :\n" + traceback.format_exc())
        return 1
    note(f"IA de lecture : {llm.nom}  |  IA de contrôle : {redacteur.nom}")
    if llm.nom == "aucun":
        note("Aucune IA configurée : rien à essayer.")
        return 1
    filtres = [x.strip().lower() for x in args.affaires.split(";") if x.strip()]
    noms = [d.name for d in sorted(Path(args.dce).iterdir()) if d.is_dir() and (not filtres or any(x in d.name.lower() for x in filtres))]
    if not noms:
        note(f"Aucun dossier de consultation dans {args.dce}.")
        return 1
    journal = None
    try:
        from rag_sie.redaction import Journal
        journal = Journal(sortie)
    except Exception:
        pass
    total = 0.0
    for nom in noms:
        cle = re.sub(r"[^0-9A-Za-z]+", "_", nom)[:30].strip("_")
        c = None
        note(f"Lecture du dossier : {nom}")
        try:
            texte, c = essai_lecture(nom, _sous_dossier(Path(args.dce), nom, r"dce") or Path(args.dce) / nom, llm)
            total += float((c.lecture_ia or {}).get("cout_usd") or 0)
            if c.lecture_ia and not c.lecture_ia.get("erreur"):     # gardée pour l'essai à l'aveugle, qui ne la repaie pas
                (sortie / f"analyse_{cle}.json").write_text(c.model_dump_json(), encoding="utf-8")
        except Exception:
            texte = f"AFFAIRE : {nom}\nERREUR pendant la lecture :\n{traceback.format_exc()}"
        (sortie / f"lecture_{cle}.txt").write_text(texte, encoding="utf-8")
        note(f"  écrit : lecture_{cle}.txt")
        if c is None or not args.archives:
            continue
        try:
            dossier = Path(args.archives) / nom
            memoire = trouver_memoire(dossier) if dossier.is_dir() else None
            if memoire is None:
                texte = f"AFFAIRE : {nom}\nAucun mémoire retrouvé dans le dossier de réponse : contrôle non fait."
            elif not points_a_controler(c):
                texte = f"AFFAIRE : {nom}\nAucun critère lu dans le dossier de consultation : contrôle non fait."
            else:
                note(f"Contrôle du mémoire : {memoire[0].name}")
                texte = essai_controle(nom, c, memoire, redacteur, journal)
                m = re.search(r"coût ([0-9.]+) \$", texte)
                total += float(m.group(1)) if m else 0.0
        except Exception:
            texte = f"AFFAIRE : {nom}\nERREUR pendant le contrôle :\n{traceback.format_exc()}"
        (sortie / f"controle_memoire_{cle}.txt").write_text(texte, encoding="utf-8")
        note(f"  écrit : controle_memoire_{cle}.txt")
    note(f"Terminé. Coût estimé des appels à l'IA : {total:.2f} $")
    return 0


if __name__ == "__main__":
    sys.exit(main())
