"""Contrôle d'un mémoire (ou d'un brouillon de section) face à ce que l'acheteur va noter.

L'acheteur note le mémoire critère par critère. Avant le dépôt, l'IA relit donc le texte comme le ferait
l'analyste de l'acheteur, avec la grille sous les yeux : pour chaque critère, sous-critère ou exigence,
le mémoire répond-il ? où ? que manque-t-il ?

Ce que l'outil garantit autour de l'IA :
- chaque phrase citée comme réponse est recherchée mot pour mot dans le mémoire ; un point déclaré « couvert »
  sans phrase retrouvée est ramené à « à vérifier » ;
- les [À COMPLÉTER : …] restants sont comptés par l'outil, pas par l'IA ;
- l'IA ne donne aucune note chiffrée et ne réécrit rien : elle signale, le bureau d'études décide ;
- l'envoi est inscrit au journal (le mémoire en cours est un document de SIE qui sort vers l'IA).
"""
from __future__ import annotations

import re
from dataclasses import asdict, dataclass, field

from .redacteurs import Redacteur
from .texte import normaliser

MAX_CARACTERES = 300_000
MAX_POINTS = 60
ORDRE = {"absent": 0, "a_verifier": 1, "partiel": 2, "couvert": 3}

CONSIGNE = """Tu relis le mémoire technique d'une entreprise d'électricité (courants forts, courants faibles, sécurité
incendie) avant son dépôt en réponse à un appel d'offres. Tu te mets à la place de la personne qui, chez
l'acheteur, notera ce mémoire avec la grille de notation sous les yeux.

On te donne la liste numérotée des points que l'acheteur va regarder (critères, sous-critères, exigences du
dossier de consultation), puis le texte du mémoire. Pour chaque point :
- statut : « couvert » si le mémoire y répond de façon précise et propre à cette affaire ;
  « partiel » s'il en parle mais de façon générale, incomplète, ou sans les éléments demandés ;
  « absent » s'il n'en dit rien ;
- extrait : la phrase du mémoire qui y répond le mieux, recopiée mot pour mot (8 à 40 mots) ; vide si « absent » ;
- commentaire : une ou deux phrases concrètes pour le bureau d'études. Ce qui manque, ce qui reste trop
  général, ce que l'acheteur demande et qu'il ne trouvera pas. Pas de compliment, pas de généralité.

Règles :
- Juge uniquement ce qui est écrit dans le mémoire. Un passage marqué [À COMPLÉTER : …] n'est pas une réponse.
- Un texte passe-partout, qui pourrait figurer dans n'importe quelle offre, est au mieux « partiel ».
- Ne donne aucune note chiffrée et ne prédis pas le classement de l'offre.
- Ne réécris pas le mémoire et n'invente aucun moyen, effectif, référence ou délai à y ajouter.
- Ne commente ni les prix ni la décision de répondre.
- Traite tous les points, dans l'ordre, un constat par numéro.
Termine par « synthese » : trois phrases au plus, les manques qui coûteraient le plus de points d'abord."""

SCHEMA = {"type": "object", "additionalProperties": False, "required": ["constats", "synthese"], "properties": {
    "constats": {"type": "array", "items": {
        "type": "object", "additionalProperties": False, "required": ["point", "statut", "extrait", "commentaire"],
        "properties": {"point": {"type": "integer"}, "statut": {"type": "string", "enum": ["couvert", "partiel", "absent"]},
                       "extrait": {"type": "string"}, "commentaire": {"type": "string"}}}},
    "synthese": {"type": "string"}}}


@dataclass
class Point:
    texte: str
    nature: str = "critere"            # critere | sous_critere | exigence
    poids: float | None = None         # pondération en %, si l'acheteur la donne
    ref: str = ""                      # identifiant côté appelant (critère, exigence), renvoyé tel quel


@dataclass
class Constat:
    point: Point
    statut: str = "a_verifier"         # couvert | partiel | absent | a_verifier
    extrait: str = ""
    extrait_verifie: bool = False
    commentaire: str = ""


@dataclass
class Controle:
    constats: list[Constat] = field(default_factory=list)
    synthese: str = ""
    a_completer: int = 0               # [À COMPLÉTER] restants dans le mémoire
    moteur: str = "aucun"
    cout_usd: float = 0.0
    erreur: str | None = None
    avertissements: list[str] = field(default_factory=list)

    def dict(self) -> dict:
        return asdict(self)

    def compte(self) -> dict[str, int]:
        out = {k: 0 for k in ORDRE}
        for c in self.constats:
            out[c.statut] = out.get(c.statut, 0) + 1
        return out

    def texte(self) -> str:
        """Compte rendu lisible, les manques d'abord."""
        if self.erreur:
            return f"Contrôle impossible : {self.erreur}"
        n = self.compte()
        lignes = [f"Contrôle du mémoire ({self.moteur}) : {n['couvert']} point(s) couvert(s), {n['partiel']} partiel(s), "
                  f"{n['absent']} absent(s), {n['a_verifier']} à vérifier. {self.a_completer} [À COMPLÉTER] restant(s)."]
        if self.synthese:
            lignes += ["", self.synthese]
        libelle = {"absent": "ABSENT", "a_verifier": "À VÉRIFIER", "partiel": "PARTIEL", "couvert": "couvert"}
        for c in sorted(self.constats, key=lambda c: (ORDRE.get(c.statut, 1), -(c.point.poids or 0))):
            poids = f" ({c.point.poids:g} %)" if c.point.poids else ""
            lignes += ["", f"[{libelle.get(c.statut, c.statut)}] {c.point.texte}{poids}"]
            if c.commentaire:
                lignes.append(f"  {c.commentaire}")
            if c.extrait:
                lignes.append(f"  Dans le mémoire{'' if c.extrait_verifie else ' (phrase NON retrouvée)'} : « {c.extrait[:300]} »")
        for a in self.avertissements:
            lignes += ["", f"! {a}"]
        return "\n".join(lignes)


def _present(extrait: str, memoire_norm: str) -> bool:
    cible = normaliser(extrait).strip(" .…\"«»")
    return len(cible) >= 8 and cible in memoire_norm


def controler(memoire: str, points: list[Point], redacteur: Redacteur, journal=None, utilisateur: str = "",
              objet_marche: str = "", effort: str | None = None) -> Controle:
    ctl = Controle(moteur=redacteur.nom, a_completer=len(re.findall(r"\[À COMPLÉTER", memoire or "", re.I)))
    points = [p for p in points if p.texte.strip()]
    if not (memoire or "").strip():
        ctl.erreur = "Le mémoire est vide."
        return ctl
    if not points:
        ctl.erreur = "Aucun critère ni exigence à contrôler : les saisir ou relancer l'analyse du dossier de consultation."
        return ctl
    if len(points) > MAX_POINTS:
        ctl.avertissements.append(f"{len(points)} points fournis : seuls les {MAX_POINTS} premiers sont contrôlés.")
        points = points[:MAX_POINTS]
    if len(memoire) > MAX_CARACTERES:
        ctl.avertissements.append(f"Mémoire très long : seuls les {MAX_CARACTERES} premiers caractères sont contrôlés.")
        memoire = memoire[:MAX_CARACTERES]
    noms = {"critere": "critère", "sous_critere": "sous-critère", "exigence": "exigence"}
    liste = "\n".join(f"[{i}] ({noms.get(p.nature, p.nature)}" + (f", {p.poids:g} % de la note" if p.poids else "") + f") {p.texte}"
                      for i, p in enumerate(points, 1))
    contenu = (f"Objet du marché : {objet_marche}\n\n" if objet_marche else "") + \
        f"Points que l'acheteur va regarder :\n{liste}\n\n=== MÉMOIRE À CONTRÔLER ===\n{memoire}"
    rep = redacteur.structurer(CONSIGNE, contenu, SCHEMA, max_tokens=20000, effort=effort)  # marge pour le raisonnement (OpenAI)
    ctl.cout_usd = rep.cout_usd
    if journal is not None:
        journal.ecrire(utilisateur=utilisateur, usage="contrôle du mémoire", moteur=redacteur.nom, externe=redacteur.externe,
                       passages=[], fichiers=[], caracteres=len(contenu), points=len(points),
                       cout_usd=round(rep.cout_usd, 4), erreur=rep.erreur)
    if rep.erreur:
        ctl.erreur = rep.erreur
        return ctl
    memoire_norm = normaliser(memoire)
    recus: dict[int, dict] = {}
    for x in (rep.donnees or {}).get("constats") or []:
        if isinstance(x, dict) and isinstance(x.get("point"), int) and 1 <= x["point"] <= len(points):
            recus.setdefault(x["point"], x)
    for i, p in enumerate(points, 1):
        x = recus.get(i)
        if x is None:
            ctl.constats.append(Constat(p, commentaire="Point non traité par l'IA : à contrôler à la main."))
            continue
        statut = x.get("statut") if x.get("statut") in ("couvert", "partiel", "absent") else "a_verifier"
        extrait = str(x.get("extrait") or "").strip()
        verifie = bool(extrait) and _present(extrait, memoire_norm)
        commentaire = str(x.get("commentaire") or "").strip()
        if statut in ("couvert", "partiel") and not verifie:
            # L'IA dit que le mémoire répond, mais la phrase citée n'y est pas : on ne la croit pas sur parole.
            statut = "a_verifier"
            commentaire = (commentaire + " " if commentaire else "") + "(Phrase citée introuvable mot pour mot dans le mémoire.)"
        ctl.constats.append(Constat(p, statut, extrait, verifie, commentaire))
    ctl.synthese = str((rep.donnees or {}).get("synthese") or "").strip()
    non_traites = sum(1 for i in range(1, len(points) + 1) if i not in recus)
    if non_traites:
        ctl.avertissements.append(f"{non_traites} point(s) non traité(s) par l'IA.")
    if ctl.a_completer:
        ctl.avertissements.append(f"{ctl.a_completer} passage(s) [À COMPLÉTER] restent dans le mémoire.")
    return ctl


def lire_points(texte: str) -> list[Point]:
    """Fichier de points, un par ligne : « intitulé ; pondération » (pondération facultative). Une ligne qui
    commence par un tiret ou des espaces est un sous-critère, une ligne qui commence par « ! » une exigence."""
    points = []
    for ligne in texte.splitlines():
        brut = ligne.rstrip()
        if not brut.strip() or brut.lstrip().startswith("#"):
            continue
        nature = "critere"
        if brut.lstrip().startswith("!"):
            nature, brut = "exigence", brut.lstrip()[1:]
        elif brut[:1] in " \t-•":
            nature = "sous_critere"
        intitule, _, poids = brut.strip(" \t-•").rpartition(";") if ";" in brut else (brut.strip(" \t-•"), "", "")
        m = re.search(r"\d+(?:[.,]\d+)?", poids)
        points.append(Point(intitule.strip(), nature, float(m.group(0).replace(",", ".")) if m else None))
    return points
