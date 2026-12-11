"""Brouillon d'une section de mémoire, appuyé sur les archives et cité.

Déroulé pour une section (ex. « 3.2 Gestion des déchets de chantier », critère valeur technique 40 %) :

1. recherche des meilleurs passages d'anciens mémoires validés, que l'utilisateur a le droit de lire :
   une recherche pour la section entière, et une de plus par élément demandé par l'acheteur ;
2. on ne garde pour l'IA que les passages « envoyables » (jamais de prix, jamais de document écarté),
   au plus 8 (14 avec les recherches par élément) et 60 000 caractères ; chaque passage retenu est envoyé
   avec le reste de son chapitre d'origine quand celui-ci est court ;
3. l'IA rédige un brouillon adapté au nouvel appel d'offres, en citant ses sources, et met
   [À COMPLÉTER : …] partout où il faut une donnée propre à l'affaire (effectifs, noms, dates,
   matériels, quantités) ;
4. chaque extrait cité est recherché mot pour mot dans les passages envoyés : sinon il est
   marqué « non vérifié » ;
5. l'envoi est inscrit au journal (qui, quand, quelle section, quels passages, combien de caractères,
   quel coût) : SIE peut contrôler à tout moment ce qui est sorti.

Le brouillon reste « proposé » : rien n'est validé sans relecture du bureau d'études.
"""
from __future__ import annotations

import json
import re
import threading
from dataclasses import asdict, dataclass, field, replace
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace

from .entrepot import BlocTrouve, Filtre
from .recherche import Contexte, Recherche
from .redacteurs import Passage, Redacteur
from .texte import empreinte_passage, nombres_absents, normaliser

MAX_PASSAGES = 8             # pour une seule recherche
MAX_REQUETES = 6             # la section entière, puis une recherche par élément demandé par l'acheteur
MAX_PASSAGES_ELARGI = 14     # quand plusieurs recherches sont réunies
MAX_CARACTERES = 60_000
MAX_SECTION = 9_000          # un chapitre d'archive plus long n'est pas envoyé en entier : seul le passage trouvé part
# Essai à l'aveugle du 09/12/2026 (affaire 25 015 rejouée) : avec 8 passages de 300 mots, 13 idées du mémoire réel
# sur 47 manquaient au brouillon alors que la plupart figuraient dans les archives, quelques paragraphes plus loin
# dans le même chapitre. D'où les chapitres entiers et la recherche par élément demandé.

CONSIGNE = """Tu aides le bureau d'études de SIE, entreprise d'électricité (courants forts, courants faibles, SSI),
à rédiger une section du mémoire technique d'une réponse à un appel d'offres public.

Tu disposes de passages d'anciens mémoires de SIE. Règles impératives :
- Appuie-toi uniquement sur ces passages et sur les informations du nouvel appel d'offres données dans la demande.
- Adapte le texte au nouvel appel d'offres : ne recopie pas les noms d'anciens clients, d'anciens chantiers ni leurs dates.
- N'invente aucune référence, aucun effectif, aucune certification, aucun matériel, aucune date, aucun engagement chiffré.
  À chaque endroit où une donnée propre à cette affaire est nécessaire, écris [À COMPLÉTER : ce qu'il faut préciser].
- Réponds point par point aux exigences de l'acheteur listées dans la demande ; si les passages ne permettent pas
  d'en traiter une, écris [À COMPLÉTER : exigence non couverte par les archives] à sa place.
  Si la demande ne liste aucune exigence, n'écris rien à ce sujet : ni rubrique « Exigences de l'acheteur »,
  ni liste de sujets que l'acheteur pourrait demander.
- Ne fais aucun calcul (somme, durée, date, pourcentage) : recopie les nombres tels qu'ils sont écrits ; si un calcul
  serait utile, écris [À COMPLÉTER : calcul à faire par le bureau d'études].
- Style de SIE : phrases simples, factuelles, à la première personne du pluriel (« nous »), au présent ou au futur,
  sans superlatifs ni formules publicitaires. Orthographe et conjugaison relues.
- Écris directement le texte de la section, en français, sans introduction ni commentaire sur ta démarche."""


@dataclass
class DemandeSection:
    titre: str
    consigne: str = ""                    # précision du bureau d'études (« insister sur le tri à la source »)
    critere: str | None = None            # critère de notation du RC
    ponderation: float | None = None
    exigences: list[str] = field(default_factory=list)   # exigences / vigilances du DCE à traiter
    objet_marche: str = ""
    lot: str | None = None
    activites: list[str] = field(default_factory=list)
    type_ouvrage: str | None = None
    requete: str | None = None            # requête de recherche imposée, sinon déduite du titre
    k: int = MAX_PASSAGES
    controler: bool = False               # relire le brouillon face au critère et aux exigences (un appel de plus à l'IA)


@dataclass
class CitationVerifiee:
    bloc_id: str
    fichier: str
    page: int
    extrait: str
    verifiee: bool


@dataclass
class Brouillon:
    titre: str
    texte: str = ""
    statut: str = "propose"               # propose | passages_seuls | erreur
    moteur: str = "aucun"
    passages: list[dict] = field(default_factory=list)
    citations: list[CitationVerifiee] = field(default_factory=list)
    a_completer: int = 0
    cout_usd: float = 0.0
    erreur: str | None = None
    avertissements: list[str] = field(default_factory=list)
    controle: dict | None = None          # relecture du brouillon face au critère et aux exigences (voir controle.py)
    recherches: list[str] = field(default_factory=list)   # les recherches faites dans les archives pour cette section

    def dict(self) -> dict:
        return asdict(self)


def requete_section(d: DemandeSection) -> str:
    return d.requete or " ".join(x for x in [d.titre, d.critere or "", d.consigne, " ".join(d.exigences[:5])] if x)


def requetes_section(d: DemandeSection, themes: list[str] = ()) -> list[str]:
    """La recherche pour la section entière, puis une par élément demandé par l'acheteur (s'il y en a au moins deux),
    à défaut une par sous-thème proposé par l'IA : une seule recherche ramène surtout des passages sur le sujet
    dominant et laisse le reste sans source."""
    if d.requete:
        return [d.requete]
    details = d.exigences if len(d.exigences) >= 2 else list(themes)
    return [requete_section(d)] + [f"{d.titre} : {e}" for e in details[:MAX_REQUETES - 1]]


CONSIGNE_THEMES = """Tu aides le bureau d'études d'une entreprise d'électricité (courants forts, courants faibles, SSI)
à retrouver, dans ses anciens mémoires techniques, de quoi rédiger un chapitre d'un nouveau mémoire.
Le titre du chapitre vient de l'acheteur et il est souvent très général. Donne 3 à 5 sous-thèmes concrets qu'un
mémoire technique de travaux traite habituellement sous ce titre, chacun en 4 à 10 mots, formulé comme un titre de
paragraphe d'un ancien mémoire. Ils servent uniquement de mots de recherche dans les archives : ne donne aucun fait,
aucun chiffre, aucun nom."""
SCHEMA_THEMES = {"type": "object", "additionalProperties": False, "required": ["themes"],
                 "properties": {"themes": {"type": "array", "items": {"type": "string"}}}}


def sous_themes(d: DemandeSection, redacteur, journal=None, utilisateur: str = "") -> tuple[list[str], float, str | None]:
    """Sous-thèmes de recherche proposés par l'IA quand l'acheteur n'a rien détaillé (« Démarche environnementale » ->
    tri des déchets, bruit, sensibilisation du personnel…). Essai à l'aveugle du 09/12/2026 : sans eux, ce chapitre
    ne ramenait que des généralités alors que les archives contenaient le détail. Sans IA : aucun sous-thème."""
    if d.requete or len(d.exigences) >= 2 or getattr(redacteur, "nom", "aucun") == "aucun" or not hasattr(redacteur, "structurer"):
        return [], 0.0, None
    contenu = "\n".join(x for x in [f"Titre du chapitre : {d.titre}", f"Critère de notation : {d.critere}" if d.critere else "",
                                    f"Objet du marché : {d.objet_marche}" if d.objet_marche else "",
                                    f"Élément demandé par l'acheteur : {d.exigences[0]}" if d.exigences else ""] if x)
    try:
        rep = redacteur.structurer(CONSIGNE_THEMES, contenu, SCHEMA_THEMES, max_tokens=2000, effort="low")
    except Exception as e:
        rep = SimpleNamespace(erreur=f"{type(e).__name__} {str(e)[:200]}", cout_usd=0.0, donnees=None)
    if journal is not None:
        journal.ecrire(utilisateur=utilisateur, usage="sous-thèmes de recherche", section=d.titre, moteur=redacteur.nom,
                       externe=getattr(redacteur, "externe", False), passages=[], fichiers=[], caracteres=len(contenu),
                       cout_usd=round(rep.cout_usd or 0.0, 4), erreur=rep.erreur)
    themes = (rep.donnees or {}).get("themes") if not rep.erreur and isinstance(rep.donnees, dict) else None
    propres = [re.sub(r"\s+", " ", str(t)).strip()[:120] for t in themes or [] if str(t).strip()]
    return propres[:MAX_REQUETES - 1], float(rep.cout_usd or 0.0), rep.erreur


def _empreinte(texte: str) -> str:
    return empreinte_passage(texte)


def _reunir(listes: list[list[BlocTrouve]]) -> list[BlocTrouve]:
    """Les résultats de plusieurs recherches, à tour de rôle (le 1er de chacune, puis le 2e…), sans doublon."""
    out, vus = [], set()
    for rang in range(max((len(x) for x in listes), default=0)):
        for liste in listes:
            if rang < len(liste):
                b = liste[rang]
                cles = {b.id, _empreinte(b.texte)}
                if not cles & vus:
                    vus |= cles
                    out.append(b)
    return out


def _chapitre(b: BlocTrouve, recherche: Recherche) -> BlocTrouve | None:
    """Le passage remplacé par son chapitre d'origine entier, si celui-ci est plus long que le passage et assez court."""
    try:
        s = recherche.section_complete(b)
    except Exception:
        return None
    texte = (s or {}).get("texte") or ""
    return replace(b, texte=texte) if len(b.texte) < len(texte) <= MAX_SECTION else None


def _passage(b: BlocTrouve) -> Passage:
    titre = f"{b.affaire}/{b.fichier.split('/')[-1]} p.{b.page}" + (f" — {b.chemin_titres}" if b.chemin_titres else "")
    return Passage(ref=str(b.id), titre=titre, texte=b.texte)


def _question(d: DemandeSection) -> str:
    lignes = [f"Section à rédiger : {d.titre}"]
    if d.lot:
        lignes.append(f"Lot : {d.lot}")
    if d.critere:
        lignes.append(f"Critère de notation : {d.critere}" + (f" ({d.ponderation:g} %)" if d.ponderation else ""))
    if d.objet_marche:
        lignes.append(f"Objet du nouveau marché : {d.objet_marche}")
    if d.exigences:
        lignes.append("Exigences et points de vigilance de l'acheteur à traiter :")
        lignes += [f"- {e}" for e in d.exigences]
    else:
        lignes.append("Exigences de l'acheteur : aucune n'est listée pour cette section.")
    if d.consigne:
        lignes.append(f"Précision du bureau d'études : {d.consigne}")
    lignes.append("Rédige la section en citant les passages utilisés.")
    return "\n".join(lignes)


class Journal:
    """journal_envois.jsonl : une ligne par envoi à l'IA (brouillon, tri des passages, contrôle du mémoire).
    Le texte envoyé n'y est pas recopié."""

    def __init__(self, dossier: Path):
        self.fichier = Path(dossier) / "journal_envois.jsonl"
        self.fichier.parent.mkdir(parents=True, exist_ok=True)

    _verrou = threading.Lock()   # le service traite plusieurs demandes à la fois

    def ecrire(self, **ligne) -> None:
        ligne = {"horodatage": datetime.now().isoformat(timespec="seconds"), **ligne}
        with self._verrou, self.fichier.open("a", encoding="utf-8") as f:
            f.write(json.dumps(ligne, ensure_ascii=False, default=str) + "\n")

    def lire(self, n: int = 100) -> list[dict]:
        if not self.fichier.exists():
            return []
        out = []
        for x in self.fichier.read_text(encoding="utf-8", errors="replace").splitlines()[-n:]:
            try:
                out.append(json.loads(x))
            except ValueError:   # ligne abîmée (arrêt brutal du serveur) : ignorée
                continue
        return out


def verifier(citations, passages: list[Passage], blocs: list[BlocTrouve]) -> list[CitationVerifiee]:
    out = []
    for c in citations:
        p, b = passages[c.passage], blocs[c.passage]
        cible = normaliser(c.extrait)
        out.append(CitationVerifiee(p.ref, b.fichier, b.page, c.extrait, len(cible) >= 8 and cible in normaliser(p.texte)))
    return out


def rediger(d: DemandeSection, recherche: Recherche, redacteur: Redacteur, filtre: Filtre, journal: Journal,
            utilisateur: str = "") -> Brouillon:
    contexte = Contexte(activites=d.activites, type_ouvrage=d.type_ouvrage, texte=d.objet_marche)
    filtre.types = filtre.types or ["memoire", "reference"]
    themes, cout_themes, panne_themes = sous_themes(d, getattr(recherche.reclasseur, "redacteur", None) or redacteur, journal, utilisateur)
    requetes = requetes_section(d, themes)
    trouves = _reunir([recherche.chercher(q, filtre, k=max(d.k, 1) + 4, contexte=contexte) for q in requetes])
    maxi = d.k if len(requetes) == 1 else max(d.k, min(MAX_PASSAGES_ELARGI, d.k + 2 * (len(requetes) - 1)))
    br = Brouillon(titre=d.titre, moteur=redacteur.nom, recherches=requetes, cout_usd=cout_themes)
    if panne_themes:
        br.avertissements.append(f"Sous-thèmes de recherche non proposés par l'IA ({panne_themes[:120]}) : une seule recherche faite.")
    envoyes: list[BlocTrouve] = []
    total = 0
    sections_vues: set = set()
    for b in trouves:
        info = {"bloc_id": b.id, "document_id": b.document_id, "fichier": b.fichier, "affaire": b.affaire, "annee": b.annee,
                "page": b.page, "titres": b.chemin_titres, "texte": b.texte, "score": round(b.score, 5), "envoye": False,
                "aussi_dans": b.aussi_dans}
        if b.scores.get("tri_ia") is not None:
            info["note_ia"] = b.scores["tri_ia"]
        if not b.envoyable:
            info["motif"] = "jamais transmis (prix ou document protégé)"
        elif b.scores.get("tri_ia") == 0:
            info["motif"] = "jugé hors sujet par l'IA au tri : non transmis à la rédaction"
        elif (b.document_id, b.section_id) in sections_vues:
            info["motif"] = "déjà transmis avec son chapitre"
        elif len(envoyes) < maxi:
            entier = _chapitre(b, recherche)
            if entier is not None and _empreinte(entier.texte) in sections_vues:
                info["motif"] = "même chapitre déjà transmis depuis une autre affaire"
            else:
                if entier is not None and total + len(entier.texte) <= MAX_CARACTERES:
                    b = entier
                    info["texte"], info["chapitre_entier"] = b.texte, True
                    sections_vues |= {(b.document_id, b.section_id), _empreinte(b.texte)}
                if total + len(b.texte) <= MAX_CARACTERES:
                    envoyes.append(b)
                    total += len(b.texte)
                    info["envoye"] = True
        br.passages.append(info)
    if not envoyes:
        br.statut = "passages_seuls"
        br.erreur = "Aucun passage d'archive comparable : section à rédiger entièrement par le bureau d'études."
        br.texte = f"[À COMPLÉTER : aucun passage comparable trouvé dans les archives pour « {d.titre} »]"
        br.a_completer = 1
        return br
    passages = [_passage(b) for b in envoyes]
    if redacteur.nom == "aucun":
        for p in br.passages:
            p["envoye"] = False
        br.statut = "passages_seuls"
        br.erreur = redacteur.rediger("", "", []).erreur
        return br
    rep = redacteur.rediger(CONSIGNE, _question(d), passages)
    journal.ecrire(utilisateur=utilisateur, usage="brouillon", section=d.titre, moteur=redacteur.nom, externe=redacteur.externe,
                   passages=[p.ref for p in passages], fichiers=sorted({b.fichier for b in envoyes}),
                   caracteres=sum(len(p.texte) for p in passages), cout_usd=round(rep.cout_usd, 4), erreur=rep.erreur)
    br.cout_usd += rep.cout_usd
    if rep.erreur:
        br.statut, br.erreur = "erreur", rep.erreur
        return br
    br.texte = rep.texte
    br.citations = verifier(rep.citations, passages, envoyes)
    br.a_completer = len(re.findall(r"\[À COMPLÉTER", br.texte, re.I))
    absents = nombres_absents(br.texte, [p.texte for p in passages] + [_question(d)])
    if absents:
        br.avertissements.append(f"Nombre(s) absent(s) des archives et de la demande, peut-être calculé(s) ou inventé(s) : "
                                 f"{', '.join(absents[:10])}. À vérifier.")
    non_verifiees = sum(1 for c in br.citations if not c.verifiee)
    if not br.citations:
        br.avertissements.append("Le brouillon ne cite aucun passage : à relire avec une attention particulière.")
    if non_verifiees:
        br.avertissements.append(f"{non_verifiees} extrait(s) cité(s) introuvable(s) mot pour mot dans les archives.")
    if d.controler and (d.critere or d.exigences):
        from .controle import Point, controler
        points = ([Point(d.critere, "critere", d.ponderation)] if d.critere else []) + [Point(e, "exigence") for e in d.exigences]
        ctl = controler(br.texte, points, redacteur, journal, utilisateur, d.objet_marche)
        br.controle = ctl.dict()
        br.cout_usd += ctl.cout_usd
        manques = [c.point.texte for c in ctl.constats if c.statut == "absent"]
        if manques:
            br.avertissements.append("Relecture du brouillon : rien sur " + " ; ".join(f"« {m[:80]} »" for m in manques[:5]) + ".")
    return br
