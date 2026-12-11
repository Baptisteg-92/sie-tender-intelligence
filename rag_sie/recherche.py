"""Recherche hybride dans les archives.

1. pour la recherche par les mots, la question est complétée par les sigles du métier
   (« SSI » ↔ « système de sécurité incendie ») ;
2. deux listes de candidats, chacune filtrée par les droits de l'utilisateur :
   - par les mots (plein texte, racinisé, sans accents) : trouve les termes exacts, les références
     de normes, les noms de matériels ;
   - par le sens (vecteurs bge-m3) : trouve « chauffage urbain » pour « réseau de chaleur » ;
3. fusion des deux classements (RRF : chaque liste vote selon le rang, pas selon le score brut) ;
4. tri facultatif des 40 meilleurs candidats : par l'IA (SIE_RAG_RECLASSEUR=ia, voir tri.py), qui lit chaque
   passage avec le nom de son affaire et le note de 0 à 3, ou par un modèle local plus fin ;
5. léger bonus aux passages de la même activité, du même type d'ouvrage, et récents
   (de l'ordre d'une ou deux places de classement : il départage, il ne renverse pas) ;
6. diversité : au plus 2 passages par affaire, et les paragraphes recopiés d'un mémoire à l'autre
   ne sont montrés qu'une fois (la version la plus récente, avec la liste des autres dossiers qui la contiennent).
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date

from .encodeurs import Encodeur, Reclasseur
from .entrepot import BlocTrouve, Filtre
from .texte import empreinte_passage, normaliser
from .vocabulaire import etendre

K_RRF = 60
# Bonus de contexte, exprimé en « places » de classement : il départage des passages proches,
# il ne fait pas passer un passage moyen devant un passage nettement meilleur.
UNITE_RRF = 1 / (K_RRF + 1) - 1 / (K_RRF + 3)
UNITE_RECLASSEMENT = 0.25
# Tri par l'IA : la note (0 à 3) décide ; à note égale, le rang de la fusion départage (au plus 0,5 point),
# puis le bonus de contexte (au plus 0,25 point : l'IA a déjà vu l'affaire d'origine et la demande).
N_TRI = 40   # tous les candidats : avec au plus 2 passages par affaire, les résultats affichés vont souvent puiser
             # au-delà du 30e candidat ; un passage que l'IA n'a pas vu ne doit pas finir derrière les hors-sujet.
POIDS_RANG_TRI = 0.5
UNITE_TRI_IA = 0.1


@dataclass
class Contexte:
    """Ce que l'on sait du nouvel appel d'offres, pour favoriser les passages comparables."""
    activites: list[str] = field(default_factory=list)
    type_ouvrage: str | None = None
    texte: str = ""   # objet du marché, lots retenus… ajouté à la requête par le sens


def fusion_rrf(listes: list[list[tuple[int, float]]], k: int = K_RRF) -> dict[int, float]:
    """Chaque liste donne 1 / (k + rang) à ses passages. Un passage absent d'une liste y est compté comme classé
    juste après le dernier : sans cela, un passage placé premier par une seule des deux recherches passerait
    derrière tous ceux que les deux ont repérés, même très loin dans chaque liste."""
    scores: dict[int, float] = {}
    for liste in listes:
        for rang, (i, _) in enumerate(liste, 1):
            scores[i] = scores.get(i, 0.0) + 1.0 / (k + rang)
    if len(listes) > 1:
        for liste in listes:
            presents = {i for i, _ in liste}
            defaut = 1.0 / (k + len(liste) + 1)
            for i in scores:
                if i not in presents:
                    scores[i] += defaut
    return scores


def _empreinte_texte(t: str) -> str:
    return empreinte_passage(t)


class Recherche:
    def __init__(self, entrepot, encodeur: Encodeur, reclasseur: Reclasseur | None = None):
        self.entrepot, self.encodeur, self.reclasseur = entrepot, encodeur, reclasseur

    def candidats(self, requete: str, filtre: Filtre, n: int = 40, mode: str = "hybride",
                  requete_sens: str | None = None) -> list[BlocTrouve]:
        listes = []
        rangs: dict[str, dict[int, int]] = {}
        if mode in ("hybride", "mots"):
            # Sigles développés pour la recherche par les mots seulement : le modèle de sens gère déjà les synonymes.
            t = self.entrepot.chercher_texte(etendre(requete), filtre, n)
            listes.append(t)
            rangs["mots"] = {i: r for r, (i, _) in enumerate(t, 1)}
        if mode in ("hybride", "sens"):
            v = self.entrepot.chercher_vecteur(self.encodeur.encoder([requete_sens or requete], requete=True)[0], filtre, n)
            listes.append(v)
            rangs["sens"] = {i: r for r, (i, _) in enumerate(v, 1)}
        fus = fusion_rrf(listes)
        ids = sorted(fus, key=lambda i: -fus[i])[:n]
        out = self.entrepot.blocs(ids)
        for b in out:
            b.score = fus[b.id]
            b.scores = {"rrf": round(fus[b.id], 5), **{k: r.get(b.id) for k, r in rangs.items()}}
        return out

    def chercher(self, requete: str, filtre: Filtre, k: int = 8, contexte: Contexte | None = None,
                 max_par_affaire: int = 2, mode: str = "hybride") -> list[BlocTrouve]:
        contexte = contexte or Contexte()
        requete_sens = f"{requete}\n{contexte.texte}".strip() if contexte.texte else None
        cands = self.candidats(requete, filtre, 40, mode, requete_sens)
        unite = UNITE_RRF
        if self.reclasseur and cands and hasattr(self.reclasseur, "noter"):
            from .tri import NOTE_NEUTRE
            login = getattr(filtre.utilisateur, "login", "") if filtre.utilisateur else ""
            notes = self.reclasseur.noter(requete, cands[:N_TRI], contexte.texte, login)
            if notes is not None:   # sinon l'IA n'a pas répondu : on garde le classement de la fusion
                for rang, b in enumerate(cands):
                    if rang < N_TRI:
                        b.scores["tri_ia"] = notes.get(b.id)
                        b.score = notes.get(b.id, NOTE_NEUTRE) + POIDS_RANG_TRI * (1 - rang / N_TRI)
                    else:   # non vu par l'IA : sous les passages jugés utiles (note 1 et plus), au-dessus des hors-sujet (0)
                        b.score = 0.6 + 0.3 * (1 - rang / len(cands))
                unite = UNITE_TRI_IA
        elif self.reclasseur and cands:
            sc = self.reclasseur.scores(requete, [f"{b.chemin_titres}\n{b.texte}" for b in cands[:N_TRI]])
            for b, s in zip(cands, sc):
                b.scores["reclassement"] = round(s, 4)
                b.score = s
            cands = sorted(cands[:N_TRI], key=lambda b: -b.score) + cands[N_TRI:]
            unite = UNITE_RECLASSEMENT
        annee = date.today().year
        for b in cands:
            points = 0.0
            if contexte.activites and set(b.activites) & set(contexte.activites):
                points += 1
            if contexte.type_ouvrage and b.type_ouvrage == contexte.type_ouvrage:
                points += 1
            if b.annee and annee - b.annee <= 5:
                points += 0.5
            b.score += points * unite
        cands.sort(key=lambda b: -b.score)
        return self.diversifier(cands, k, max_par_affaire)

    @staticmethod
    def diversifier(cands: list[BlocTrouve], k: int, max_par_affaire: int) -> list[BlocTrouve]:
        """Les mémoires reprennent souvent les mêmes paragraphes d'une affaire à l'autre. Un paragraphe recopié
        n'est montré qu'une fois, à la place de sa copie la mieux classée : on affiche la version la plus récente
        et on note dans « aussi_dans » les autres dossiers qui la contiennent."""
        groupes: dict[str, list[BlocTrouve]] = {}
        for b in cands:
            groupes.setdefault(_empreinte_texte(b.texte), []).append(b)
        out, par_affaire = [], {}
        for copies in groupes.values():   # dans l'ordre de la copie la mieux classée
            b = max(copies, key=lambda c: c.annee or 0)
            if par_affaire.get(b.affaire, 0) >= max_par_affaire:
                continue
            par_affaire[b.affaire] = par_affaire.get(b.affaire, 0) + 1
            b.score = max(c.score for c in copies)
            b.aussi_dans = sorted({c.fichier for c in copies if c.fichier != b.fichier})
            out.append(b)
            if len(out) >= k:
                break
        return out

    def section_complete(self, b: BlocTrouve) -> dict | None:
        s = self.entrepot.section(b.document_id, b.section_id)
        return {"titres": s[0], "texte": s[1]} if s else None

    def affaires_similaires(self, description: str, filtre: Filtre, k: int = 5) -> list[dict]:
        """Affaires passées les plus proches : somme des 3 meilleurs passages de chacune."""
        cands = self.candidats(description, filtre, 100)
        par_affaire: dict[str, list[BlocTrouve]] = {}
        for b in cands:
            par_affaire.setdefault(b.affaire, []).append(b)
        out = []
        for affaire, bl in par_affaire.items():
            bl.sort(key=lambda b: -b.score)
            out.append({"affaire": affaire, "score": round(sum(b.score for b in bl[:3]), 5), "annee": bl[0].annee,
                        "type_ouvrage": bl[0].type_ouvrage, "activites": bl[0].activites, "passages": len(bl),
                        "exemple": {"fichier": bl[0].fichier, "page": bl[0].page, "titres": bl[0].chemin_titres}})
        return sorted(out, key=lambda x: -x["score"])[:k]
