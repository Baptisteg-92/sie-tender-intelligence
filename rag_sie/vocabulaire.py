"""Sigles du métier.

Un mémoire écrit « SSI », la question dit « système de sécurité incendie » (ou l'inverse) : la recherche par les
mots ne fait pas le lien toute seule. Avant de chercher, on ajoute donc à la question la forme longue des sigles
qu'elle contient, et le sigle des formes longues qu'elle contient.

La liste ci-dessous couvre le vocabulaire courant du bâtiment et des marchés publics. SIE la complète sans toucher
au code, avec un fichier « sigles.csv » (une ligne « SIGLE;forme longue ») placé dans le dossier SIE_RAG_DONNEES,
ou désigné par la variable SIE_RAG_SIGLES. Les sigles qui sont aussi des mots courants (PV, PIC, ECS) sont
volontairement absents : ils ajouteraient du bruit.
"""
from __future__ import annotations

import os
import re
from pathlib import Path

from .texte import jetons, normaliser

SIGLES = {
    # sécurité incendie
    "SSI": "système de sécurité incendie", "CMSI": "centralisateur de mise en sécurité incendie",
    "SDI": "système de détection incendie", "DAS": "dispositifs actionnés de sécurité",
    "BAES": "bloc autonome d'éclairage de sécurité", "ERP": "établissement recevant du public",
    "IGH": "immeuble de grande hauteur",
    # électricité et lots techniques
    "CFO": "courants forts", "CFA": "courants faibles", "VDI": "voix données images",
    "GTB": "gestion technique du bâtiment", "GTC": "gestion technique centralisée",
    "CVC": "chauffage ventilation climatisation", "TGBT": "tableau général basse tension", "HTA": "haute tension",
    "IRVE": "infrastructure de recharge de véhicules électriques",
    # chantier, sécurité, qualité, environnement
    "PPSPS": "plan particulier de sécurité et de protection de la santé", "PGC": "plan général de coordination",
    "SPS": "sécurité et protection de la santé", "CSPS": "coordonnateur sécurité et protection de la santé",
    "EPI": "équipements de protection individuelle", "PAQ": "plan d'assurance qualité",
    "QSE": "qualité sécurité environnement", "RSE": "responsabilité sociétale des entreprises",
    "SOGED": "schéma d'organisation et de gestion des déchets", "SOSED": "schéma d'organisation et de suivi de l'élimination des déchets",
    "DICT": "déclaration d'intention de commencement de travaux", "PMR": "personnes à mobilité réduite",
    # déroulement du marché
    "DOE": "dossier des ouvrages exécutés", "DIUO": "dossier d'intervention ultérieure sur l'ouvrage",
    "OPR": "opérations préalables à la réception", "GPA": "garantie de parfait achèvement",
    "OPC": "ordonnancement pilotage coordination", "MOE": "maîtrise d'œuvre", "MOA": "maîtrise d'ouvrage",
    "AMO": "assistance à maîtrise d'ouvrage", "BIM": "maquette numérique",
    "CCTP": "cahier des clauses techniques particulières", "CCAP": "cahier des clauses administratives particulières",
    "DPGF": "décomposition du prix global et forfaitaire", "BPU": "bordereau des prix unitaires",
    "DQE": "détail quantitatif estimatif",
}

_CACHE: dict[str, tuple[float, dict[str, str]]] = {}


def _fichier() -> Path | None:
    v = os.getenv("SIE_RAG_SIGLES")
    if v:
        return Path(v)
    d = os.getenv("SIE_RAG_DONNEES")
    return Path(d) / "sigles.csv" if d else None


def sigles() -> dict[str, str]:
    """Liste intégrée, complétée ou corrigée par le fichier de SIE s'il existe (relu quand il change)."""
    f = _fichier()
    try:
        date = f.stat().st_mtime if f else None
    except OSError:
        date = None
    if date is None:
        return SIGLES
    cle = str(f)
    if cle not in _CACHE or _CACHE[cle][0] != date:
        d = dict(SIGLES)
        for ligne in f.read_text(encoding="utf-8-sig", errors="replace").splitlines():
            s, _, long = ligne.partition(";")
            if s.strip() and long.strip() and not s.strip().startswith("#"):
                d[s.strip().upper()] = long.strip()
        _CACHE[cle] = (date, d)
    return _CACHE[cle][1]


def _contient(suite: list[str], partie: list[str]) -> bool:
    n = len(partie)
    return bool(n) and any(suite[i:i + n] == partie for i in range(len(suite) - n + 1))


def etendre(requete: str, table: dict[str, str] | None = None) -> str:
    """La question, suivie des formes longues de ses sigles et des sigles de ses formes longues."""
    table = sigles() if table is None else table
    mots = set(re.findall(r"[a-z0-9]+", normaliser(requete)))
    racines = jetons(requete)
    ajouts = []
    for sigle, long in table.items():
        s = sigle.lower()
        if s in mots:
            if not _contient(racines, jetons(long)):
                ajouts.append(long)
        elif _contient(racines, jetons(long)):
            ajouts.append(sigle)
    return f"{requete} ({' ; '.join(ajouts)})" if ajouts else requete
