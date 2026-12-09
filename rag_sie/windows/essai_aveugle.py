"""Essai « à l'aveugle » du RAG : on rejoue un appel d'offres passé comme s'il arrivait aujourd'hui.

Pour une affaire dont on a le dossier de consultation ET le mémoire que SIE avait réellement rendu :
  1. le dossier de consultation est analysé (règles + IA), ce qui donne les chapitres à rédiger ;
  2. chaque chapitre est rédigé à partir des archives, l'affaire rejouée étant CACHÉE à la recherche, ainsi que
     les affaires plus récentes qu'elle (elles n'existaient pas à l'époque) ;
  3. le brouillon est comparé au mémoire réellement rendu : pour chaque idée que SIE avait écrite, le brouillon
     l'a-t-il reprise, en partie, laissée « à compléter », ou manquée ? Chaque phrase citée est revérifiée.

Lancement : python essai_aveugle.py --dce DOSSIER_DCE --archives DOSSIER_ARCHIVES --sortie DOSSIER [--affaires "25 015"]
Un fichier aveugle_<affaire>.txt par affaire, et essai_aveugle_suivi.txt pour l'avancement.
"""
from __future__ import annotations

import argparse
import re
import sys
import time
import traceback
from collections import Counter
from pathlib import Path

RACINE = Path(__file__).resolve().parents[2]
for _p in (str(RACINE), str(Path(__file__).resolve().parent)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

MAX_SECTIONS = 6
MAX_MEMOIRE = 150_000

CONSIGNE = """Tu aides à évaluer un outil d'aide à la rédaction de mémoires techniques, pour une entreprise d'électricité
qui répond à des appels d'offres. Pour un chapitre du mémoire, tu reçois :
- le BROUILLON écrit par l'outil à partir d'anciennes affaires, sans connaître le mémoire réel ;
- le MÉMOIRE RÉEL que l'entreprise avait rendu pour cet appel d'offres.

Ce que tu rends :
1. « idees » : au plus 12 idées du MÉMOIRE RÉEL qui répondent à ce chapitre (engagement, méthode, moyen, mesure
   concrète). Laisse de côté ce qui relève d'un autre chapitre. Pour chacune :
   - « idee » : l'idée en une phrase courte ;
   - « extrait_reel » : 6 à 30 mots recopiés lettre pour lettre du mémoire réel ;
   - « statut » : « repris » si le brouillon dit la même chose ; « partiel » s'il l'aborde sans le dire aussi
     précisément ; « a_completer » si le brouillon a prévu l'endroit avec une mention [À COMPLÉTER] parce que
     l'information est propre à ce chantier (nom, date, effectif, lieu, quantité) ; « absent » sinon ;
   - « extrait_brouillon » : pour « repris » et « partiel », 6 à 30 mots recopiés lettre pour lettre du brouillon ;
     vide sinon.
2. « ajouts » : au plus 6 points utiles pour ce chapitre que le brouillon contient et que le mémoire réel ne
   contenait pas, chacun avec « idee » et « extrait_brouillon » recopié du brouillon.
3. « avis » : deux ou trois phrases simples, sans chiffre inventé : ce brouillon aurait-il servi de base de travail,
   et que resterait-il à faire au bureau d'études ?
Si le mémoire réel ne traite pas du tout ce chapitre, rends « idees » vide et dis-le dans « avis »."""

SCHEMA = {
    "type": "object", "additionalProperties": False, "required": ["idees", "ajouts", "avis"],
    "properties": {
        "idees": {"type": "array", "items": {
            "type": "object", "additionalProperties": False,
            "required": ["idee", "extrait_reel", "statut", "extrait_brouillon"],
            "properties": {"idee": {"type": "string"}, "extrait_reel": {"type": "string"},
                           "statut": {"type": "string", "enum": ["repris", "partiel", "a_completer", "absent"]},
                           "extrait_brouillon": {"type": "string"}}}},
        "ajouts": {"type": "array", "items": {
            "type": "object", "additionalProperties": False, "required": ["idee", "extrait_brouillon"],
            "properties": {"idee": {"type": "string"}, "extrait_brouillon": {"type": "string"}}}},
        "avis": {"type": "string"},
    },
}

LIBELLES = {"repris": "REPRIS", "partiel": "PARTIEL", "a_completer": "À COMPLÉTER", "absent": "ABSENT", "a_verifier": "À VÉRIFIER"}
ORDRE = ["repris", "partiel", "a_completer", "absent", "a_verifier"]


def rang_affaire(nom: str) -> tuple[int, int] | None:
    """« 25 015 ENS-PSL… » -> (25, 15) : année et numéro d'ordre, pour savoir quelle affaire précède l'autre."""
    m = re.match(r"\s*(\d{2})\s+(\d{1,3})\b", nom)
    return (int(m.group(1)), int(m.group(2))) if m else None


def affaires_a_cacher(nom: str, toutes: list[str]) -> list[str]:
    """L'affaire rejouée, et celles qui sont plus récentes : elles n'existaient pas quand SIE a répondu."""
    r = rang_affaire(nom)
    plus_recentes = [a for a in toutes if a != nom and r and rang_affaire(a) and rang_affaire(a) > r]
    return [nom] + sorted(plus_recentes)


def sections_a_rediger(c, maxi: int = MAX_SECTIONS) -> list[dict]:
    """Un chapitre par sous-critère technique noté (à défaut, par critère), dans l'ordre de l'acheteur, hors prix."""
    prix = re.compile(r"\bprix\b|financi|montant|\bco[uû]ts?\b", re.I)
    out = []
    for cr in c.criteres:
        if prix.search(cr.intitule):
            continue
        if cr.sous_criteres:
            for sc in cr.sous_criteres:
                out.append({"titre": sc.intitule, "critere": f"{cr.intitule} : {sc.intitule}", "ponderation": sc.ponderation,
                            "exigences": [e.intitule for e in sc.sous_criteres][:8]})
        else:
            out.append({"titre": cr.intitule, "critere": cr.intitule, "ponderation": cr.ponderation, "exigences": []})
    return out[:maxi]


def comparer_au_reel(section: dict, brouillon: str, memoire: str, redacteur, journal=None) -> dict:
    """Idées du mémoire réel retrouvées ou non dans le brouillon. Les phrases citées sont revérifiées : une idée
    dont l'extrait n'est pas dans le mémoire réel est écartée ; un « repris » sans phrase du brouillon retrouvée
    repasse « à vérifier »."""
    from rag_sie.controle import _present
    from rag_sie.texte import normaliser

    res = {"idees": [], "ajouts": [], "avis": "", "cout_usd": 0.0, "erreur": None, "ecartees": 0}
    contenu = (f"Chapitre : {section['titre']}\n" + (f"Critère de notation : {section['critere']}\n" if section.get("critere") else "")
               + f"\n=== BROUILLON DE L'OUTIL ===\n{brouillon}\n\n=== MÉMOIRE RÉEL ===\n{memoire[:MAX_MEMOIRE]}")
    rep = redacteur.structurer(CONSIGNE, contenu, SCHEMA, max_tokens=12000)
    res["cout_usd"] = float(rep.cout_usd or 0.0)
    if journal is not None:
        journal.ecrire(utilisateur="essai aveugle", usage="comparaison au mémoire réel", moteur=redacteur.nom,
                       externe=getattr(redacteur, "externe", False), passages=[], fichiers=[], caracteres=len(contenu),
                       cout_usd=round(res["cout_usd"], 4), erreur=rep.erreur)
    if rep.erreur or not isinstance(rep.donnees, dict):
        res["erreur"] = rep.erreur or "réponse inexploitable"
        return res
    reel, brouillon_norm = normaliser(memoire), normaliser(brouillon)
    for x in rep.donnees.get("idees") or []:
        if not isinstance(x, dict) or not str(x.get("idee") or "").strip():
            continue
        extrait_reel = str(x.get("extrait_reel") or "").strip()
        if not _present(extrait_reel, reel):
            res["ecartees"] += 1          # l'idée n'est pas prouvée par une phrase du mémoire réel
            continue
        statut = x.get("statut") if x.get("statut") in ("repris", "partiel", "a_completer", "absent") else "a_verifier"
        extrait_b = str(x.get("extrait_brouillon") or "").strip()
        if statut in ("repris", "partiel") and not _present(extrait_b, brouillon_norm):
            statut = "a_verifier"
        res["idees"].append({"idee": str(x["idee"]).strip(), "statut": statut, "extrait_reel": extrait_reel,
                             "extrait_brouillon": extrait_b if statut in ("repris", "partiel") else ""})
    for x in rep.donnees.get("ajouts") or []:
        if isinstance(x, dict) and str(x.get("idee") or "").strip() and _present(str(x.get("extrait_brouillon") or ""), brouillon_norm):
            res["ajouts"].append({"idee": str(x["idee"]).strip(), "extrait_brouillon": str(x["extrait_brouillon"]).strip()})
    res["avis"] = str(rep.donnees.get("avis") or "").strip()
    return res


def _compte(idees: list[dict]) -> str:
    n = Counter(i["statut"] for i in idees)
    noms = {"repris": "reprise(s)", "partiel": "en partie", "a_completer": "laissée(s) « à compléter »", "absent": "absente(s)",
            "a_verifier": "à vérifier"}
    return ", ".join(f"{n[s]} {noms[s]}" for s in ORDRE if n[s]) or "aucune"


def essai_affaire(nom: str, c, memoire: tuple[Path, str], moteur, journal=None, note=print) -> tuple[str, float]:
    from rag_sie.entrepot import Filtre
    from rag_sie.redaction import DemandeSection, rediger

    fichier, reel = memoire
    toutes = [a for a in moteur.entrepot.affaires() if a]
    cachees = affaires_a_cacher(nom, toutes)
    restantes = [a for a in toutes if a not in cachees]
    sections = sections_a_rediger(c)
    objet = c.fiche.objet.valeur or c.fiche.intitule.valeur or ""
    activites = sorted({a for lot in c.lots for a in lot.activites})
    t0, cout, fuite, blocs, toutes_idees = time.time(), 0.0, 0, [], []
    for i, s in enumerate(sections, 1):
        note(f"  chapitre {i}/{len(sections)} : {s['titre'][:70]}")
        d = DemandeSection(s["titre"], critere=s["critere"], ponderation=s["ponderation"], exigences=s["exigences"],
                           objet_marche=objet, activites=activites)
        br = rediger(d, moteur.recherche, moteur.redacteur, Filtre(exclure_affaires=list(cachees)), moteur.journal, "essai aveugle")
        cout += br.cout_usd
        envoyes = [p for p in br.passages if p.get("envoye")]
        fuite += sum(1 for p in br.passages if p.get("affaire") in cachees)
        L = ["", "-" * 78, f"CHAPITRE {i} : {s['titre']}" + (f"  ({s['ponderation']:g})" if s["ponderation"] else "")]
        if s["exigences"]:
            L.append("  Éléments attendus par l'acheteur : " + " ; ".join(s["exigences"]))
        sources = Counter(p.get("affaire", "?") for p in envoyes)
        if len(br.recherches) > 1:
            L.append(f"  Recherches dans les archives : {len(br.recherches)} (le chapitre, puis : "
                     + " ; ".join(r.split(" : ", 1)[-1][:70] for r in br.recherches[1:]) + ")")
        L.append("  Affaires utilisées : " + (" ; ".join(f"{a[:40]} ({n})" for a, n in sources.most_common()) or "aucune"))
        L += [f"  ! {x}" for x in br.avertissements]
        if not br.texte:
            L.append(f"  PAS DE BROUILLON : {br.erreur or 'aucun passage trouvé dans les archives restantes'}")
            blocs.append("\n".join(L))
            continue
        ok = sum(1 for x in br.citations if x.verifiee)
        L.append(f"  Brouillon : {len(br.texte)} caractères, {ok} citation(s) vérifiée(s) sur {len(br.citations)}, "
                 f"{br.a_completer} [À COMPLÉTER]")
        cmp_ = comparer_au_reel(s, br.texte, reel, moteur.redacteur, journal)
        cout += cmp_["cout_usd"]
        if cmp_["erreur"]:
            L.append(f"  COMPARAISON IMPOSSIBLE : {cmp_['erreur']}")
        else:
            toutes_idees += cmp_["idees"]
            L.append(f"  Idées du mémoire réel pour ce chapitre : {len(cmp_['idees'])} ({_compte(cmp_['idees'])})"
                     + (f" ; {cmp_['ecartees']} écartée(s) faute de phrase exacte" if cmp_["ecartees"] else ""))
            for x in sorted(cmp_["idees"], key=lambda x: ORDRE.index(x["statut"])):
                L.append(f"    [{LIBELLES[x['statut']]}] {x['idee']}")
                L.append(f"        mémoire réel : « {x['extrait_reel'][:220]} »")
                if x["extrait_brouillon"]:
                    L.append(f"        brouillon    : « {x['extrait_brouillon'][:220]} »")
            if cmp_["ajouts"]:
                L.append(f"  Points utiles du brouillon absents du mémoire réel : {len(cmp_['ajouts'])}")
                L += [f"    + {x['idee']}" for x in cmp_["ajouts"]]
            if cmp_["avis"]:
                L.append(f"  Avis : {cmp_['avis']}")
        L += ["", "  BROUILLON", *("    " + ligne for ligne in br.texte.splitlines())]
        blocs.append("\n".join(L))
    tete = [f"ESSAI À L'AVEUGLE : {nom}", "=" * 78,
            f"Mémoire réellement rendu, caché à l'outil : {fichier.name} ({len(reel)} caractères)",
            f"Affaires cachées : {len(cachees)} (l'affaire rejouée" + (f" et {len(cachees) - 1} plus récente(s)" if len(cachees) > 1 else "") + ")",
            f"Affaires disponibles pour la rédaction : {len(restantes)} ({' ; '.join(a[:28] for a in restantes) or 'aucune'})",
            "Contrôle : " + ("aucun passage ne vient d'une affaire cachée" if not fuite else f"ATTENTION, {fuite} passage(s) viennent d'une affaire cachée"),
            f"Chapitres rédigés : {len(sections)}  |  durée {time.time() - t0:.0f} s  |  coût {cout:.2f} $",
            f"IA de rédaction : {moteur.redacteur.nom}  |  tri des passages : {getattr(moteur.reclasseur, 'nom', 'aucun')}", ""]
    if c.lecture_ia and c.lecture_ia.get("erreur"):
        tete.append(f"! Dossier de consultation lu par les règles seules (lecture par l'IA impossible : {c.lecture_ia['erreur']})")
    if not sections:
        tete.append("Aucun critère technique lu dans le dossier de consultation : rien à rédiger.")
    elif toutes_idees:
        tete += [f"BILAN : {len(toutes_idees)} idées relevées dans le mémoire réel, dont {_compte(toutes_idees)}.",
                 "À lire avec prudence : les mémoires de SIE se ressemblent d'une affaire à l'autre, ce qui favorise l'outil ;",
                 "et c'est une IA qui compare, ses phrases citées sont vérifiées mais pas son jugement."]
    return "\n".join(tete + blocs), cout


def charger_analyse(nom: str, cle: str, dce: Path, dossiers: list[Path], llm, note=print):
    """Analyse du dossier de consultation : relue depuis analyse_<cle>.json si elle existe (un essai précédent l'a
    payée), sinon faite maintenant avec l'IA et gardée."""
    from sie_tender.models import Consultation
    from sie_tender.pipeline import analyser_dce

    for d in dossiers:
        f = d / f"analyse_{cle}.json"
        if f.exists():
            try:
                c = Consultation.model_validate_json(f.read_text(encoding="utf-8"))
                if c.criteres:
                    note(f"  analyse du dossier reprise de {f.name}")
                    return c, 0.0
            except Exception:
                pass
    note("  analyse du dossier de consultation (règles puis IA)")
    c = analyser_dce(dce, None, llm)
    try:
        (dossiers[0] / f"analyse_{cle}.json").write_text(c.model_dump_json(), encoding="utf-8")
    except Exception:
        pass
    return c, float((c.lecture_ia or {}).get("cout_usd") or 0)


def main(argv=None, llm=None, moteur=None, analyses: dict | None = None) -> int:
    from essai_ia import _sous_dossier, trouver_memoire

    ap = argparse.ArgumentParser()
    ap.add_argument("--dce", required=True)
    ap.add_argument("--archives", required=True)
    ap.add_argument("--sortie", required=True)
    ap.add_argument("--affaires", default="", help="morceaux de noms d'affaires séparés par « ; » (défaut : toutes)")
    ap.add_argument("--analyses", default="", help="autre dossier où chercher des analyses déjà faites (analyse_*.json)")
    args = ap.parse_args(argv)
    sortie = Path(args.sortie)
    sortie.mkdir(parents=True, exist_ok=True)
    suivi = sortie / "essai_aveugle_suivi.txt"
    suivi.write_text("", encoding="utf-8")

    def note(msg: str) -> None:
        print(msg, flush=True)
        with suivi.open("a", encoding="utf-8") as f:
            f.write(f"{time.strftime('%H:%M:%S')} {msg}\n")

    try:
        if moteur is None:
            from rag_sie.moteur import Moteur
            moteur = Moteur()
        if llm is None and analyses is None:
            from sie_tender.llm import client
            llm = client()
    except Exception:
        note("Préparation impossible :\n" + traceback.format_exc())
        return 1
    if getattr(moteur.redacteur, "nom", "aucun") == "aucun":
        note("Aucune IA de rédaction configurée : rien à essayer.")
        return 1
    note(f"IA de rédaction : {moteur.redacteur.nom}  |  tri : {getattr(moteur.reclasseur, 'nom', 'aucun')}")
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
    dossiers = [sortie] + ([Path(args.analyses)] if args.analyses else [])
    total = 0.0
    for nom in noms:
        cle = re.sub(r"[^0-9A-Za-z]+", "_", nom)[:30].strip("_")
        note(f"Affaire rejouée : {nom}")
        try:
            dossier = Path(args.archives) / nom
            memoire = trouver_memoire(dossier) if dossier.is_dir() else None
            if memoire is None:
                texte = f"ESSAI À L'AVEUGLE : {nom}\nAucun mémoire retrouvé dans le dossier de réponse : rien à quoi comparer."
            else:
                if analyses is not None:
                    c, cout_lecture = analyses[nom], 0.0
                else:
                    c, cout_lecture = charger_analyse(nom, cle, _sous_dossier(Path(args.dce), nom, r"dce") or Path(args.dce) / nom,
                                                      dossiers, llm, note)
                texte, cout = essai_affaire(nom, c, memoire, moteur, journal, note)
                total += cout + cout_lecture
        except Exception:
            texte = f"ESSAI À L'AVEUGLE : {nom}\nERREUR :\n{traceback.format_exc()}"
        (sortie / f"aveugle_{cle}.txt").write_text(texte, encoding="utf-8")
        note(f"  écrit : aveugle_{cle}.txt")
    note(f"Terminé. Coût estimé des appels à l'IA : {total:.2f} $")
    return 0


if __name__ == "__main__":
    sys.exit(main())
