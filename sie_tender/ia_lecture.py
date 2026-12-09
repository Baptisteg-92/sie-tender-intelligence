"""L'IA en second lecteur du dossier de consultation.

Les règles (expressions régulières) lisent bien les dossiers dont elles connaissent la mise en page. Sur des
dossiers réels jamais vus, elles ratent souvent les critères de notation, l'objet, la date limite d'un acheteur
privé, ou prennent le règlement pour un cadre de réponse. L'IA relit donc les mêmes pièces et rend sa propre
lecture : fiche, lots, critères et sous-critères, pièces à remettre, plan imposé pour le mémoire, points de
vigilance. L'outil rapproche ensuite les deux lectures :

- les deux disent la même chose : l'information est marquée « confirmée par l'IA » ;
- les règles n'avaient rien : la lecture de l'IA est prise, avec sa source ;
- les deux diffèrent : la lecture de l'IA est proposée, l'ancienne valeur est gardée à côté, et le tout reste
  « à vérifier » par SIE ;
- SIE a déjà corrigé ou validé : rien n'est touché.

Ce que l'outil garantit autour de l'IA :
- chaque élément rendu doit citer un extrait ; l'extrait est recherché lettre pour lettre dans les pages
  envoyées. Introuvable : l'élément est écarté et le journal le dit ;
- aucun calcul n'est demandé à l'IA ; la somme des pondérations est vérifiée par l'outil ;
- la décision GO / NO GO, les lots retenus, les prix restent à SIE.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

from .ingestion import piece_generique
from .llm import AucunLLM, ClientLLM, PageDoc
from .models import (CategorieExigence, Champ, Consultation, Critere, Exigence, Lot, Piece, PieceAFournir, Source,
                     Statut, TypePiece)
from .texte import normaliser

CHAMPS = {
    "reference": "numéro ou référence de la consultation",
    "intitule": "intitulé de la consultation, tel que l'acheteur l'écrit",
    "objet": "objet du marché : nature des travaux et site, en une phrase recopiée",
    "lieu": "adresse ou lieu d'exécution des travaux",
    "maitre_ouvrage": "maître d'ouvrage ou acheteur (nom de l'organisme)",
    "maitre_oeuvre": "maître d'œuvre (nom du cabinet ou du bureau d'études), s'il y en a un",
    "procedure": "type de procédure (procédure adaptée, appel d'offres ouvert, consultation privée…)",
    "date_limite_remise": "date et heure limites de remise des offres, recopiées telles qu'écrites",
    "date_limite_questions": "date limite pour poser des questions, ou la règle écrite (« 10 jours avant… »)",
    "visite": "ce que le dossier dit de la visite du site (dates, modalités), recopié",
    "visite_obligatoire": "« oui » si la visite est obligatoire, « non » si elle est facultative ou conseillée",
    "visite_sur_rdv": "« oui » si la visite se fait sur rendez-vous, sinon « non »",
    "fiche_visite_signee": "« oui » si une attestation de visite signée doit être jointe à l'offre, sinon « non »",
    "contacts": "courriels ou personnes à contacter côté acheteur",
    "duree_validite_offres": "délai de validité des offres",
    "architecte": "architecte, s'il est nommé",
    "coordonnateur_sps": "coordonnateur SPS, s'il est nommé",
    "coordinateur_ssi": "coordinateur SSI, s'il est nommé",
}
OUI_NON = {"visite_obligatoire", "visite_sur_rdv", "fiche_visite_signee"}

CONSIGNE = """Tu assistes le bureau d'études d'une entreprise d'électricité (courants forts, courants faibles, sécurité
incendie) qui répond à des appels d'offres, publics ou privés. Tu lis les pièces d'un dossier de consultation et
tu en tires ce dont le bureau d'études a besoin pour décider de répondre et préparer son offre.

Les pages sont numérotées [n], avec le nom du fichier et le numéro de page. Règles impératives :
- Appuie-toi uniquement sur ces pages. N'invente rien et ne complète rien avec ce que tu sais par ailleurs.
- Chaque élément rendu porte « page » (le numéro [n]) et « extrait » : 8 à 30 mots recopiés lettre pour lettre
  depuis cette page, qui prouvent l'élément. Un élément sans extrait exact sera écarté.
- Ne fais aucun calcul : pas de date déduite, pas de durée convertie, pas de somme. Recopie les dates, heures,
  pourcentages et montants tels qu'ils sont écrits.
- Si une information ne figure pas dans les pages, ne rends pas l'élément. Ne rends jamais de valeur vide.
- Si deux pièces se contredisent, ou si un avis rectificatif ou des questions-réponses modifient une date ou une
  règle, retiens la version la plus récente et signale-le dans « remarques ».

Ce que tu rends :
1. « champs » : les rubriques de la fiche de renseignement trouvées dans le dossier. Rubriques possibles :
{rubriques}
2. « lots » : la liste complète des lots (numéro, intitulé). Marché non alloti : un seul lot, numéro « 1 »,
   intitulé « Lot unique ».
3. « criteres » : la grille de notation complète, dans l'ordre du document. « niveau » 1 pour un critère, 2 pour
   un sous-critère, 3 pour un élément d'appréciation rattaché au sous-critère qui le précède. « ponderation » :
   le nombre écrit (pourcentage, coefficient ou points), sans unité, vide s'il n'y en a pas. N'oublie pas le prix.
4. « pieces_a_remettre » : chaque pièce que le candidat doit remettre, « etape » candidature ou offre.
5. « cadre_memoire » : « impose » vrai si l'acheteur fournit un cadre de réponse, une trame ou un plan imposé pour
   le mémoire technique ; « chapitres » : les titres imposés, dans l'ordre, recopiés. Les articles du règlement
   de la consultation ne sont pas des chapitres de mémoire. Sinon « impose » faux et « chapitres » vide.
6. « vigilances » : au plus 25 points qui engagent l'entreprise ou peuvent faire rejeter l'offre : cause
   d'élimination, visite ou pièce obligatoire, pénalités, délais d'exécution, travail en site occupé ou horaires
   imposés, clause d'insertion ou environnementale, qualification exigée. Une clause courante sans enjeu n'en est
   pas un. « resume » : le point en une phrase simple.
7. « remarques » : contradictions entre pièces, informations attendues mais absentes (pas de règlement, pas de
   date limite, critères sans pondération), modifications en cours de consultation.

Une « lettre de consultation » tient lieu de règlement chez un acheteur privé. Les rubriques oui / non ne se
remplissent que si le dossier le dit clairement."""

_SRC = {"page": {"type": "integer"}, "extrait": {"type": "string"}}


def _objet(proprietes: dict) -> dict:
    return {"type": "object", "additionalProperties": False, "required": list(proprietes), "properties": proprietes}


SCHEMA = _objet({
    "champs": {"type": "array", "items": _objet({"nom": {"type": "string", "enum": list(CHAMPS)}, "valeur": {"type": "string"}, **_SRC})},
    "lots": {"type": "array", "items": _objet({"numero": {"type": "string"}, "intitule": {"type": "string"}, **_SRC})},
    "criteres": {"type": "array", "items": _objet({"intitule": {"type": "string"}, "ponderation": {"type": "string"},
                                                   "niveau": {"type": "integer"}, **_SRC})},
    "pieces_a_remettre": {"type": "array", "items": _objet({"intitule": {"type": "string"},
                                                            "etape": {"type": "string", "enum": ["candidature", "offre"]}, **_SRC})},
    "cadre_memoire": _objet({"impose": {"type": "boolean"}, "page": {"type": "integer"},
                             "chapitres": {"type": "array", "items": _objet({"numero": {"type": "string"}, "titre": {"type": "string"}})}}),
    "vigilances": {"type": "array", "items": _objet({
        "categorie": {"type": "string", "enum": ["eliminatoire", "penalite", "planning", "site_occupe", "RSE", "administrative", "technique"]},
        "resume": {"type": "string"}, **_SRC})},
    "remarques": {"type": "array", "items": {"type": "string"}},
})

_NOM_REGLES = re.compile(r"reglement|consultation|\brc\b|\brpao\b", re.I)
_NOM_CADRE = re.compile(r"cadre|memoire|\bcrt\b|trame|liste des? (?:documents|pieces)|questions?|reponses?|rectificati|modificati|\bavis\b", re.I)
_NOM_DIAG = re.compile(r"amiante|plomb|diagnostic|\bdta\b|\brat\b|geotechni|\bpgc\b|charte|notice", re.I)


def pages_a_lire(pieces: list[Piece], max_car: int, lots: list | None = None) -> list[PageDoc]:
    """Pages envoyées à l'IA, les plus utiles d'abord : règlement ou lettre de consultation, cadre de réponse,
    avis et questions-réponses, acte d'engagement, clauses administratives, puis annexes courtes et clauses
    techniques. Jamais les bordereaux de prix ni les plans. Une pièce trop longue est coupée en fin de liste.

    Quand le marché a plusieurs lots, les pièces des lots qui relèvent des métiers de SIE passent avant les
    diagnostics, et celles des autres lots (gros œuvre, peinture...) tout à la fin : si le plafond est atteint,
    c'est le cahier technique d'un lot que SIE ne fera pas qui est coupé, pas le sien."""
    metiers = {l.numero for l in (lots or []) if l.activites}
    hors_metier = {l.numero for l in (lots or []) if not l.activites} if metiers else set()

    def rang(p: Piece) -> int:
        if p.lot in hors_metier and p.type not in (TypePiece.RC, TypePiece.AE, TypePiece.CCAP):
            return 8 if p.type == TypePiece.CCTP else 7
        nom = normaliser(p.fichier.replace("_", " ").replace("-", " "))
        if p.type == TypePiece.RC or (_NOM_REGLES.search(nom) and p.type not in (TypePiece.CCAP, TypePiece.CCTP)):
            return 0
        if _NOM_CADRE.search(nom) and p.type not in (TypePiece.CCAP, TypePiece.CCTP):
            return 1
        if p.type == TypePiece.AE:
            return 2
        if p.type == TypePiece.CCAP:
            return 3
        if _NOM_DIAG.search(nom):
            return 6
        return 5 if p.type == TypePiece.CCTP else 4

    retenues = [p for p in pieces if p.lisible and p.pages and p.type not in (TypePiece.DPGF, TypePiece.BPU, TypePiece.PLAN)
                and not piece_generique(p.fichier)]
    out, total = [], 0
    for p in sorted(retenues, key=lambda p: (rang(p), p.fichier)):
        for pg in p.pages:
            if not pg.texte.strip():
                continue
            if total + len(pg.texte) > max_car:
                break
            out.append(PageDoc(p.fichier, pg.numero, pg.texte))
            total += len(pg.texte)
    return out


def pages_laissees(pieces: list[Piece], pages: list[PageDoc]) -> list[str]:
    """Pièces lisibles qui ne sont pas parties en entier vers l'IA (plafond atteint) : « nom (3 pages sur 40) »."""
    envoyees: dict[str, int] = {}
    for pg in pages:
        envoyees[pg.fichier] = envoyees.get(pg.fichier, 0) + 1
    out = []
    for p in pieces:
        if not (p.lisible and p.pages) or p.type in (TypePiece.DPGF, TypePiece.BPU, TypePiece.PLAN) or piece_generique(p.fichier):
            continue
        total = sum(1 for pg in p.pages if pg.texte.strip())
        n = envoyees.get(p.fichier, 0)
        if n < total:
            out.append(f"{p.fichier} ({n} page(s) sur {total})" if n else f"{p.fichier} (non envoyée, {total} pages)")
    return out


def _cle(texte: str) -> str:
    """Lettres et chiffres seulement : la comparaison ignore les espaces, la ponctuation et les retours à la ligne
    du PDF, mais pas un mot ni un chiffre."""
    return re.sub(r"[^a-z0-9]", "", normaliser(texte))


class _Pages:
    """Retrouve un extrait dans les pages envoyées : d'abord la page citée, puis les autres (l'IA peut se tromper
    d'un numéro). Un extrait coupé par « … » est vérifié morceau par morceau, sur la même page."""

    def __init__(self, pages: list[PageDoc], pieces: list[Piece]):
        self.pages, self.cles = pages, [_cle(p.texte) for p in pages]
        self.piece_id = {p.fichier: p.id for p in pieces}

    def source(self, numero, extrait: str) -> Source | None:
        morceaux = [m for m in (_cle(x) for x in re.split(r"…|\.\.\.|\[\.\.\.\]", str(extrait or ""))) if m]
        if not morceaux or sum(len(m) for m in morceaux) < 12:
            return None
        ordre = list(range(len(self.pages)))
        if isinstance(numero, int) and 1 <= numero <= len(self.pages):
            ordre.remove(numero - 1)
            ordre.insert(0, numero - 1)
        for i in ordre:
            if all(m in self.cles[i] for m in morceaux):
                p = self.pages[i]
                return Source(piece_id=self.piece_id.get(p.fichier, ""), fichier=p.fichier, page=p.page,
                              extrait=re.sub(r"\s+", " ", str(extrait)).strip()[:400])
        return None


@dataclass
class BilanLecture:
    moteur: str = "aucun"
    cout_usd: float = 0.0
    pages_envoyees: int = 0
    caracteres: int = 0
    erreur: str | None = None
    confirmes: list[str] = field(default_factory=list)
    completes: list[str] = field(default_factory=list)
    corriges: list[str] = field(default_factory=list)
    ecartes: list[str] = field(default_factory=list)      # citation introuvable
    remarques: list[str] = field(default_factory=list)
    non_envoyees: list[str] = field(default_factory=list)  # pièces coupées ou laissées de côté (plafond d'envoi)

    def resume(self) -> str:
        if self.erreur:
            return f"Lecture par l'IA ({self.moteur}) impossible : {self.erreur}"
        return (f"Lecture par l'IA ({self.moteur}) : {len(self.confirmes)} confirmé(s), {len(self.completes)} complété(s), "
                f"{len(self.corriges)} en désaccord avec les règles (à vérifier), {len(self.ecartes)} écarté(s) faute de citation "
                f"exacte ; {self.pages_envoyees} pages envoyées, coût {self.cout_usd:.3f} $."
                + (f" Pièces non lues en entier par l'IA : {' ; '.join(self.non_envoyees[:8])}." if self.non_envoyees else ""))


def _meme_valeur(a: str, b: str) -> bool:
    ca, cb = _cle(a), _cle(b)
    if not ca or not cb:
        return False
    if ca == cb:
        return True
    court, long_ = sorted((ca, cb), key=len)
    return len(court) >= 6 and court in long_


def _nombre(texte) -> float | None:
    m = re.search(r"\d+(?:[.,]\d+)?", str(texte or ""))
    return float(m.group(0).replace(",", ".")) if m else None


def _appeler(llm: ClientLLM, consigne: str, contenu: str) -> dict | None:
    try:
        return llm.json(consigne, contenu, schema=SCHEMA, max_tokens=40000)
    except TypeError:   # moteur qui ne connaît pas les schémas
        return llm.json(consigne, contenu)


def plafond_lecture(llm) -> int:
    """Nombre de caractères du dossier envoyés à l'IA pour la relecture. SIE_LECTURE_MAX_CAR le règle ; sinon
    celui du moteur (`lecture_max`), sinon son plafond habituel."""
    import os

    try:
        regle = int(os.getenv("SIE_LECTURE_MAX_CAR", "0"))
    except ValueError:
        regle = 0
    return regle or int(getattr(llm, "lecture_max", 0) or (getattr(llm, "contexte_max", 60_000) or 60_000) * 0.9)


def relire_analyse(c: Consultation, llm: ClientLLM, cadre: list | None = None) -> tuple[BilanLecture, list | None]:
    """Fait relire le dossier par l'IA et rapproche sa lecture de celle des règles, dans `c`.
    Renvoie le bilan et le cadre de réponse à utiliser pour la trame du mémoire (celui des règles ou celui de l'IA)."""
    bilan = BilanLecture(moteur=getattr(llm, "nom", "aucun"))
    if llm is None or isinstance(llm, AucunLLM):
        return bilan, cadre
    pages = pages_a_lire(c.pieces, plafond_lecture(llm), c.lots)
    if not pages:
        bilan.erreur = "aucune pièce lisible à transmettre"
        return bilan, cadre
    bilan.pages_envoyees, bilan.caracteres = len(pages), sum(len(p.texte) for p in pages)
    bilan.non_envoyees = pages_laissees(c.pieces, pages)
    corps = "\n".join(f"\n[{i}] {p.titre}\n{p.texte}" for i, p in enumerate(pages, 1))
    if bilan.non_envoyees:
        # Dit à l'IA ce qui manque parce que NOUS ne l'avons pas envoyé : elle ne doit pas le signaler comme un
        # défaut du dossier de l'acheteur.
        corps += ("\n\nNote de l'outil : pour tenir dans la limite d'envoi, ces pièces du dossier ne t'ont pas été transmises "
                  "en entier. Elles existent bien : ne signale pas leur absence comme une anomalie du dossier.\n- "
                  + "\n- ".join(bilan.non_envoyees[:30]))
    consigne = CONSIGNE.replace("{rubriques}", "\n".join(f"   - {k} : {v}" for k, v in CHAMPS.items()))
    rep = _appeler(llm, consigne, corps + "\n\nRends ta lecture du dossier.")
    bilan.cout_usd = float(getattr(llm, "dernier_cout", 0.0) or 0.0)
    if not isinstance(rep, dict):
        bilan.erreur = getattr(llm, "derniere_erreur", None) or "réponse inexploitable"
        c.journal.append(bilan.resume())
        return bilan, cadre
    idx = _Pages(pages, c.pieces)
    _champs(c, rep.get("champs"), idx, bilan)
    _lots(c, rep.get("lots"), idx, bilan)
    _criteres(c, rep.get("criteres"), idx, bilan)
    _pieces(c, rep.get("pieces_a_remettre"), idx, bilan)
    _vigilances(c, rep.get("vigilances"), idx, bilan)
    cadre = _cadre(c, rep.get("cadre_memoire"), idx, bilan, cadre, pages)
    bilan.remarques = [str(r).strip() for r in rep.get("remarques") or [] if str(r).strip()][:15]
    if getattr(llm, "reponse_coupee", False):
        bilan.remarques.insert(0, "La réponse de l'IA a été interrompue avant la fin : sa lecture est partielle "
                                  "(les dernières rubriques, souvent les points de vigilance, peuvent manquer).")
    c.journal.append(bilan.resume())
    for libelle, noms in (("confirmé par l'IA", bilan.confirmes), ("complété par l'IA", bilan.completes),
                          ("désaccord entre les règles et l'IA, à vérifier", bilan.corriges),
                          ("proposition de l'IA écartée (citation introuvable)", bilan.ecartes)):
        if noms:
            c.journal.append(f"Lecture IA : {libelle} : {' ; '.join(noms[:30])}.")
    for r in bilan.remarques:
        c.journal.append(f"Lecture IA, remarque : {r[:400]}")
    return bilan, cadre


def _liste(x) -> list[dict]:
    return [e for e in x if isinstance(e, dict)] if isinstance(x, list) else []


def _champs(c: Consultation, recus, idx: _Pages, bilan: BilanLecture) -> None:
    actuels = c.fiche.champs()
    for r in _liste(recus):
        nom, valeur = r.get("nom"), re.sub(r"\s+", " ", str(r.get("valeur") or "")).strip()
        if nom not in CHAMPS or not valeur or nom not in actuels:
            continue
        avant = actuels[nom]
        if avant.statut in (Statut.CORRIGE, Statut.VALIDE):
            continue
        if nom in OUI_NON:
            valeur = normaliser(valeur)
            if valeur not in ("oui", "non"):
                continue
        src = idx.source(r.get("page"), r.get("extrait"))
        if src is None:
            bilan.ecartes.append(nom)
            continue
        if not avant.valeur:
            setattr(c.fiche, nom, Champ(valeur=valeur, source=src, statut=Statut.EXTRAIT, methode="llm", lecture_ia="complete"))
            bilan.completes.append(nom)
        elif _meme_valeur(avant.valeur, valeur):
            if nom not in OUI_NON and len(_cle(valeur)) > len(_cle(avant.valeur)) and len(valeur) <= 200:
                # Les règles n'avaient qu'un fragment (« Immobilière » pour « Immobilière 3F ») : valeur complète gardée.
                setattr(c.fiche, nom, Champ(valeur=valeur, source=src, statut=avant.statut, methode="llm",
                                            valeur_avant=avant.valeur, lecture_ia="confirme"))
            else:
                avant.lecture_ia = "confirme"
            bilan.confirmes.append(nom)
        else:
            setattr(c.fiche, nom, Champ(valeur=valeur, source=src, statut=Statut.A_VERIFIER, methode="llm_correction",
                                        valeur_avant=avant.valeur, lecture_ia="corrige"))
            bilan.corriges.append(f"{nom} (règles : « {avant.valeur[:60]} »)")
    if c.fiche.intitule.valeur is None and c.fiche.objet.valeur:
        c.fiche.intitule = c.fiche.objet.model_copy()


def _lots(c: Consultation, recus, idx: _Pages, bilan: BilanLecture) -> None:
    lus: dict[str, Lot] = {}
    for r in _liste(recus):
        m = re.search(r"\d{1,2}", str(r.get("numero") or ""))
        intitule = re.sub(r"\s+", " ", str(r.get("intitule") or "")).strip()
        if not m or not intitule:
            continue
        src = idx.source(r.get("page"), r.get("extrait"))
        if src is None:
            bilan.ecartes.append(f"lot {m.group(0)}")
            continue
        lus.setdefault(str(int(m.group(0))), Lot(numero=str(int(m.group(0))), intitule=intitule, source=src))
    if not lus:
        return
    regles = {l.numero: l for l in c.lots}
    sans_source = all(l.source is None or "à vérifier" in l.intitule for l in c.lots)
    if set(regles) == set(lus):
        for num, l in regles.items():
            if l.source is None or "à vérifier" in l.intitule or (len(lus) == 1 and len(lus[num].intitule) > len(l.intitule)):
                l.intitule, l.source = lus[num].intitule, lus[num].source
        bilan.confirmes.append(f"lots ({len(lus)})")
    elif sans_source:
        c.lots = sorted(lus.values(), key=lambda l: int(l.numero))
        bilan.completes.append(f"lots ({len(lus)})")
    else:
        bilan.corriges.append(f"lots (règles : {', '.join(sorted(regles, key=int))} ; IA : {', '.join(sorted(lus, key=int))})")
        for num, l in lus.items():   # on ne retire rien : les lots vus par l'IA seule sont ajoutés, à vérifier
            if num not in regles:
                l.intitule += " (lot relevé par l'IA seule, à vérifier)"
                c.lots.append(l)
        c.lots.sort(key=lambda l: int(l.numero))


def _arbre_criteres(recus, idx: _Pages, bilan: BilanLecture) -> list[Critere]:
    racine: list[Critere] = []
    pile: list[tuple[int, Critere]] = []
    for r in _liste(recus):
        intitule = re.sub(r"\s+", " ", str(r.get("intitule") or "")).strip(" .:-–")
        if not intitule:
            continue
        src = idx.source(r.get("page"), r.get("extrait"))
        if src is None:
            bilan.ecartes.append(f"critère « {intitule[:40]} »")
            continue
        niveau = r.get("niveau") if isinstance(r.get("niveau"), int) and 1 <= r["niveau"] <= 3 else 1
        cr = Critere(intitule=intitule, ponderation=_nombre(r.get("ponderation")), source=src, methode="llm")
        while pile and pile[-1][0] >= niveau:
            pile.pop()
        (pile[-1][1].sous_criteres if pile else racine).append(cr)
        pile.append((niveau, cr))
    return racine


def _poids(criteres: list[Critere]) -> list[float]:
    return sorted(c.ponderation or 0.0 for c in criteres)


def _criteres(c: Consultation, recus, idx: _Pages, bilan: BilanLecture) -> None:
    lus = _arbre_criteres(recus, idx, bilan)
    if not lus:
        return
    total = sum(cr.ponderation or 0 for cr in lus)
    complet = abs(total - 100) <= 0.5 or abs(total - 1) <= 0.005   # somme faite par l'outil, pas par l'IA
    for cr in lus:
        cr.statut = Statut.EXTRAIT if complet else Statut.A_VERIFIER
    if not c.criteres:
        c.criteres = lus
        bilan.completes.append(f"critères de notation ({len(lus)}" + ("" if complet else ", somme différente de 100") + ")")
    elif _poids(c.criteres) == _poids(lus) and len(lus) > 0:
        for regle, ia in zip(sorted(c.criteres, key=lambda x: x.ponderation or 0), sorted(lus, key=lambda x: x.ponderation or 0)):
            if len(ia.sous_criteres) > len(regle.sous_criteres):
                regle.sous_criteres = ia.sous_criteres   # l'IA détaille davantage : on garde son détail
        bilan.confirmes.append(f"critères de notation ({len(lus)})")
    else:
        avant = " ; ".join(f"{x.intitule[:40]} {x.ponderation:g}" if x.ponderation else x.intitule[:40] for x in c.criteres)
        for cr in lus:
            cr.statut = Statut.A_VERIFIER
        c.criteres = lus
        bilan.corriges.append(f"critères de notation (règles : {avant[:200]})")


def _pieces(c: Consultation, recus, idx: _Pages, bilan: BilanLecture) -> None:
    connues = [(_cle(p.intitule), p) for p in c.pieces_a_fournir]
    ajoutees = confirmees = 0
    for r in _liste(recus):
        intitule = re.sub(r"\s+", " ", str(r.get("intitule") or "")).strip(" .:-–")
        if not intitule:
            continue
        src = idx.source(r.get("page"), r.get("extrait"))
        if src is None:
            bilan.ecartes.append(f"pièce « {intitule[:40]} »")
            continue
        cle = _cle(intitule)
        meme = next((p for k, p in connues if k == cle or (len(min(k, cle, key=len)) >= 5 and (k in cle or cle in k))), None)
        if meme is not None:
            if meme.statut == Statut.A_VERIFIER:
                meme.statut = Statut.EXTRAIT
            confirmees += 1
            continue
        p = PieceAFournir(intitule=intitule[:200], etape=r.get("etape") if r.get("etape") in ("candidature", "offre") else "offre",
                          source=src, statut=Statut.EXTRAIT, methode="llm")
        c.pieces_a_fournir.append(p)
        connues.append((cle, p))
        ajoutees += 1
    if confirmees:
        bilan.confirmes.append(f"pièces à remettre ({confirmees})")
    if ajoutees:
        bilan.completes.append(f"pièces à remettre ({ajoutees})")
        c.pieces_a_fournir.sort(key=lambda x: (x.etape != "candidature", x.intitule))


def _vigilances(c: Consultation, recus, idx: _Pages, bilan: BilanLecture) -> None:
    nouvelles: list[Exigence] = []
    vues: set[str] = set()
    for r in _liste(recus)[:40]:
        cat = r.get("categorie")
        if cat not in CategorieExigence._value2member_map_:
            continue
        src = idx.source(r.get("page"), r.get("extrait"))
        if src is None:
            bilan.ecartes.append(f"vigilance « {str(r.get('resume') or '')[:40]} »")
            continue
        cle = _cle(src.extrait)[:120]
        if cle in vues:
            continue
        vues.add(cle)
        lot = next((p.lot for p in c.pieces if p.fichier == src.fichier), None)
        nouvelles.append(Exigence(lot=lot, categorie=CategorieExigence(cat), texte=src.extrait, source=src, methode="llm",
                                  resume=re.sub(r"\s+", " ", str(r.get("resume") or "")).strip()[:300] or None))
    if not nouvelles:
        return
    # Les exigences des règles qui disent la même chose sont retirées : celle de l'IA, résumée, passe en tête.
    cles = [_cle(e.texte) for e in nouvelles]
    restantes = [e for e in c.exigences if not any(k[:80] in _cle(e.texte) for k in cles if len(k) >= 30)]
    c.exigences = nouvelles + restantes
    bilan.completes.append(f"points de vigilance ({len(nouvelles)})")


def _cadre(c: Consultation, recu, idx: _Pages, bilan: BilanLecture, cadre: list | None, pages: list[PageDoc]) -> list | None:
    from .f6_archives import ChapitreCadre

    if not isinstance(recu, dict) or not isinstance(recu.get("impose"), bool):
        return cadre
    if not recu["impose"]:
        if cadre:
            source = cadre[0].source
            # Les règles avaient vu un cadre de réponse, l'IA non : on garde la trame par critères, plus sûre,
            # sauf si le fichier s'appelle lui-même « cadre de réponse ».
            if not re.search(r"cadre[\s_-]*de[\s_-]*r[ée]ponse|\bcrt\b", source.fichier, re.I):
                bilan.corriges.append(f"cadre de réponse (règles : {source.fichier[:60]} ; IA : pas de plan imposé)")
                c.cadre_reponse = None
                return None
        return cadre
    chapitres: list[ChapitreCadre] = []
    for ch in _liste(recu.get("chapitres")):
        titre = re.sub(r"\s+", " ", str(ch.get("titre") or "")).strip(" .:-–")
        src = idx.source(recu.get("page"), titre) if len(_cle(titre)) >= 12 else None
        if src is None and len(_cle(titre)) >= 4:   # titre court (« Planning ») : cherché sur la page citée seulement
            n = recu.get("page")
            if isinstance(n, int) and 1 <= n <= len(pages) and _cle(titre) in idx.cles[n - 1]:
                p = pages[n - 1]
                src = Source(piece_id=idx.piece_id.get(p.fichier, ""), fichier=p.fichier, page=p.page, extrait=titre)
        if src is None:
            bilan.ecartes.append(f"chapitre du mémoire « {titre[:40]} »")
            continue
        numero = str(ch.get("numero") or len(chapitres) + 1).strip(" .")
        chapitres.append(ChapitreCadre(numero, titre, min(numero.count(".") + 1, 3), src))
    if len(chapitres) < 2:
        return cadre
    memes = cadre and [_cle(x.titre) for x in cadre] == [_cle(x.titre) for x in chapitres]
    (bilan.confirmes if memes else bilan.corriges if cadre else bilan.completes).append(f"plan imposé du mémoire ({len(chapitres)} chapitres)")
    c.cadre_reponse = chapitres[0].source
    return chapitres
