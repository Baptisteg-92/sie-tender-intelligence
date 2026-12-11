"""Tri des passages trouvés par l'IA (SIE_RAG_RECLASSEUR=ia).

La recherche ramène une trentaine de passages candidats. Les mots et le sens trouvent « ce qui ressemble » ;
ils ne savent pas juger si un passage répond vraiment à la demande, ni tenir compte du dossier d'où il vient
(« SSI dans une école » : le mot « école » n'est souvent que dans le nom de l'affaire). L'IA lit donc chaque
candidat, avec le nom de son affaire, et lui donne une note de 0 à 3.

Garde-fous :
- seuls les passages « envoyables » partent (jamais de prix ni de document protégé) ; les autres gardent leur
  place d'origine avec une note neutre ;
- un paragraphe recopié dans plusieurs mémoires n'est envoyé qu'une fois ;
- chaque passage est limité à MAX_CARACTERES caractères : une note n'a pas besoin du texte entier ;
- si l'IA ne répond pas, ou répond de travers, la recherche garde son classement habituel : le tri par l'IA
  améliore le résultat, il n'en est jamais une condition ;
- chaque envoi est inscrit au journal (qui, quand, quels passages, combien de caractères, quel coût).
"""
from __future__ import annotations

import threading
import time
from collections import OrderedDict

from .entrepot import BlocTrouve
from .redacteurs import Redacteur
from .texte import empreinte_passage, normaliser

MAX_CARACTERES = 1200
NOTE_NEUTRE = 1.0   # passage non envoyé ou non noté : ni mis en avant, ni écarté

CONSIGNE = """Tu aides le bureau d'études d'une entreprise d'électricité (courants forts, courants faibles, sécurité
incendie) à retrouver, dans ses anciens dossiers de réponse à des appels d'offres, les passages réutilisables
pour une nouvelle demande.

On te donne une demande, puis des passages numérotés. Chaque passage commence par une ligne d'en-tête :
le dossier de l'affaire d'origine, le fichier et les titres de la section.

Note chaque passage de 0 à 3 :
3 = répond directement à la demande : le bureau d'études peut s'en servir tel quel ou presque ;
2 = traite le même sujet, utile en partie ;
1 = sujet voisin, peu utile ;
0 = hors sujet, ou sans contenu réutilisable (titre seul, sommaire, bordereau, formulaire vide).

Sers-toi de l'en-tête : quand la demande précise un type de site, de client ou de travaux (école, hôpital,
parking, désenfumage, tribunal…), un passage issu d'une affaire qui y correspond vaut plus qu'un passage
semblable issu d'une affaire sans rapport. Les noms de dossiers sont abrégés par l'entreprise
(« SSI » = système de sécurité incendie, « EM » ou « EE » = école).
Juge le contenu, pas la longueur. Note tous les passages, une note par numéro."""

SCHEMA = {"type": "object", "additionalProperties": False, "required": ["notes"], "properties": {
    "notes": {"type": "array", "items": {"type": "object", "additionalProperties": False, "required": ["passage", "note"],
                                         "properties": {"passage": {"type": "integer"}, "note": {"type": "integer"}}}}}}


def _empreinte(texte: str) -> str:
    return empreinte_passage(texte)


def _entete(b: BlocTrouve) -> str:
    return f"Affaire : {b.affaire} | Fichier : {b.fichier.split('/')[-1]} | Section : {b.chemin_titres or 'sans titre'}"


class ReclasseurIA:
    """Note les passages candidats. `noter` renvoie {identifiant du passage: note}, ou None si l'IA n'a pas
    donné de réponse exploitable (l'appelant garde alors son classement)."""

    def __init__(self, redacteur: Redacteur, journal=None, effort: str = "low", max_caracteres: int = MAX_CARACTERES):
        self.redacteur, self.journal, self.effort, self.max_caracteres = redacteur, journal, effort, max_caracteres
        self.nom = f"ia:{redacteur.nom}"
        self.appels, self.echecs, self.cout_usd, self.duree_s = 0, 0, 0.0, 0.0
        self._memoire: OrderedDict[tuple, dict[int, float]] = OrderedDict()
        self._verrou = threading.Lock()   # plusieurs utilisateurs cherchent en même temps

    def noter(self, requete: str, blocs: list[BlocTrouve], contexte: str = "", utilisateur: str = "") -> dict[int, float] | None:
        groupes: OrderedDict[str, list[BlocTrouve]] = OrderedDict()
        for b in blocs:
            if b.envoyable:
                groupes.setdefault(_empreinte(b.texte), []).append(b)
        if not groupes:
            return None
        cle = (requete, contexte, tuple(c[0].id for c in groupes.values()))
        with self._verrou:
            if cle in self._memoire:
                return self._memoire[cle]
        envoyes = [copies[0] for copies in groupes.values()]
        corps = "\n\n".join(f"[{i}] {_entete(b)}\n{b.texte[:self.max_caracteres]}" for i, b in enumerate(envoyes, 1))
        demande = f"Demande : {requete}" + (f"\nNouvel appel d'offres : {contexte}" if contexte else "")
        debut = time.time()
        rep = self.redacteur.structurer(CONSIGNE, f"{demande}\n\nPassages :\n\n{corps}", SCHEMA, max_tokens=4000, effort=self.effort)
        self.appels += 1
        self.duree_s += time.time() - debut
        self.cout_usd += rep.cout_usd
        notes = self._lire(rep.donnees, len(envoyes)) if not rep.erreur else None
        if self.journal is not None:
            self.journal.ecrire(utilisateur=utilisateur, usage="tri des passages", moteur=self.redacteur.nom,
                                externe=self.redacteur.externe, passages=[str(b.id) for b in envoyes],
                                fichiers=sorted({b.fichier for b in envoyes}),
                                caracteres=sum(min(len(b.texte), self.max_caracteres) for b in envoyes),
                                cout_usd=round(rep.cout_usd, 4), erreur=rep.erreur or (None if notes else "notes illisibles"))
        if not notes:
            self.echecs += 1
            return None
        out: dict[int, float] = {}
        for i, copies in enumerate(groupes.values(), 1):
            if i in notes:
                for b in copies:
                    out[b.id] = notes[i]
        with self._verrou:
            self._memoire[cle] = out
            if len(self._memoire) > 64:
                self._memoire.popitem(last=False)
        return out

    @staticmethod
    def _lire(donnees: dict | None, n: int) -> dict[int, float] | None:
        """Notes valides seulement. Moins de la moitié des passages notés : réponse rejetée."""
        notes: dict[int, float] = {}
        for x in (donnees or {}).get("notes") or []:
            if isinstance(x, dict) and isinstance(x.get("passage"), int) and isinstance(x.get("note"), (int, float)) \
                    and 1 <= x["passage"] <= n:
                notes[x["passage"]] = float(min(max(x["note"], 0), 3))
        return notes if len(notes) * 2 >= n else None

    def bilan(self) -> str:
        if not self.appels:
            return "aucun appel"
        return (f"{self.appels} appel(s), {self.echecs} sans réponse exploitable, {self.duree_s / self.appels:.1f} s par recherche "
                f"en moyenne, coût total {self.cout_usd:.3f} $ (soit {self.cout_usd / self.appels:.4f} $ par recherche)")
