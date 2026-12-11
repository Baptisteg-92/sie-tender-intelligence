"""Métadonnées d'un document d'archive : affaire, année, type, activité, type d'ouvrage, statut.

Organisation attendue (à confirmer avec SIE) : un dossier par affaire sous la racine.

    \\\\serveur\\memoires\\2023_college_jean_moulin\\memoire_technique_definitif.docx

Si le dossier d'affaire contient un affaire.json, ses valeurs priment :
    {"annee": 2023, "activite": ["CFO", "SSI"], "type_ouvrage": "enseignement", "resultat": "gagné"}
Sinon, les valeurs sont déduites du nom et du texte, et restent indicatives.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from pathlib import Path

from .texte import normaliser

ACTIVITES = {
    "CFO": r"courants? forts?|\bcfo\b|tgbt|tableau general basse tension|distribution electrique|eclairage|prises de courant|liaisons? equipotentielles?|groupe electrogene",
    "CFA": r"courants? faibles?|\bcfa\b|\bvdi\b|baie de brassage|controle d.?acces|videosurveillance|videoprotection|interphonie|intrusion",
    "SSI": r"\bssi\b|securite incendie|alarme incendie|detection incendie|\bcmsi\b|\bsdi\b|desenfumage",
    "CVC": r"\bcvc\b|chauffage|ventilation|climatisation|\bvmc\b|\bcta\b|pompe a chaleur",
    "Plomberie": r"plomberie|sanitaires?|eau chaude sanitaire|\becs\b|evacuations? eaux",
}
TYPES_OUVRAGE = {
    "enseignement": r"ecole|college|lycee|groupe scolaire|universite|creche|maternelle|enseignement",
    "santé": r"hopital|ehpad|clinique|centre hospitalier|maison de sante|medico",
    "logement": r"logements?|residence|habitat|bailleur",
    "bureaux": r"bureaux|tertiaire|siege social",
    "sport": r"gymnase|piscine|stade|complexe sportif|salle de sport",
    "culture": r"mediatheque|bibliotheque|theatre|musee|conservatoire|cinema",
    "administration": r"mairie|hotel de ville|prefecture|tribunal|caserne|gendarmerie|commissariat",
    "industrie": r"usine|industriel|atelier|entrepot|logistique",
}


@dataclass
class Meta:
    affaire: str
    annee: int | None = None
    type_doc: str = "autre"          # memoire | dce | prix | attestation | reference | fiche_technique | autre
    activites: list[str] = field(default_factory=list)
    type_ouvrage: str | None = None
    valide: bool | None = None       # mémoires seulement : validé / remis, ou brouillon
    resultat: str | None = None      # gagné / perdu, si SIE le renseigne
    titre: str = ""


def type_document(nom: str, debut: str, chemin: str = "") -> str:
    n = normaliser(nom.replace("_", " ").replace("-", " "))
    c = normaliser(chemin.replace("\\", "/"))
    # Cadre de réponse technique rempli par SIE (dossier de réponse) = mémoire ; vierge dans le DCE = pièce du DCE.
    if re.search(r"\bcrt\b|cadre de reponse", n):
        return "memoire" if re.search(r"dossier de reponse|/offre/", c) else "dce"
    if re.search(r"(?:^|/)\d*\s*dce/", c):  # y compris le cadre de mémoire vierge fourni par l'acheteur
        return "prix" if re.search(r"\bdpgf\b|\bbpu\b|\bdqe\b", n) else "dce"
    # Fiches techniques de fabricants, courriers de rejet, accusés de dépôt : jamais des mémoires.
    if re.search(r"/ft/|/ft [^/]*/|fiches? (?:techniques?|produits?)|/rejet/", c) or re.search(r"^ft\b|fiches? techniques?", n):
        return "fiche_technique" if not re.search(r"/rejet/", c) else "autre"
    if re.search(r"preuves? de depot|accuse de reception|\b\d{14}\s+\d{6,}\b|^\S*\d{6,}\s+\d{12,}", n):
        return "autre"
    d = normaliser(debut[:1500])
    for texte in (n, d):
        if re.search(r"memoire|methodologi|note technique|offre technique|dossier technique", texte):
            return "memoire"
        if re.search(r"\bdpgf\b|\bbpu\b|\bdqe\b|decomposition du prix|bordereau des prix|detail quantitatif|\bdevis\b", texte):
            return "prix"
        if re.search(r"\brc\b|\bcctp\b|\bccap\b|\bae\b|reglement de (?:la )?consultation|cahier des clauses|acte d.?engagement", texte):
            return "dce"
        if re.search(r"attestation|certificat|qualifelec|qualibat|kbis|urssaf|assurance", texte):
            return "attestation"
        if re.search(r"references?\b|liste des chantiers", texte):
            return "reference"
    return "autre"


def _detecter(motifs: dict[str, str], texte: str, seuil: int) -> list[str]:
    comptes = {k: len(re.findall(m, texte)) for k, m in motifs.items()}
    return [k for k, c in sorted(comptes.items(), key=lambda x: -x[1]) if c >= seuil]


_DOSSIER_ANNEE = re.compile(r"^(?:affaires?|annees?|archives?|ao)?[\s_-]*((?:19|20)\d\d)$")


def parties_affaire(parts: tuple[str, ...] | list[str]) -> int:
    """Nombre de niveaux de dossiers qui désignent l'affaire : 1 (« 22 003 TJI NANTERRE/… »), ou 2 quand les affaires
    sont rangées par année (« 2022/22 003 TJI NANTERRE/… », « Affaires 2022/… »). Sans cela, toute une année
    passerait pour une seule affaire (au plus 2 passages par affaire dans les résultats)."""
    if len(parts) > 2 and _DOSSIER_ANNEE.match(normaliser(parts[0]).strip()):
        return 2
    return 1


def affaire_de(rel: str) -> str:
    parts = rel.split("/")
    return parts[parties_affaire(parts) - 1] if len(parts) > 1 else "(racine)"


def metadonnees(racine: Path, chemin: Path, texte: str, motif_valides: str) -> Meta:
    rel = chemin.relative_to(racine)
    n_aff = parties_affaire(rel.parts)
    affaire = rel.parts[n_aff - 1] if len(rel.parts) > 1 else "(racine)"
    dossier_affaire = racine.joinpath(*rel.parts[:n_aff])
    fiche: dict = {}
    if len(rel.parts) > 1 and (dossier_affaire / "affaire.json").exists():
        try:
            fiche = json.loads((dossier_affaire / "affaire.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            fiche = {}
    m = Meta(affaire=affaire, titre=chemin.stem.replace("_", " "))
    annee = fiche.get("annee")
    if not annee:
        a = re.search(r"(?<!\d)(19[89]\d|20[0-4]\d)(?!\d)", affaire)
        # Archives SIE : « 22 003 TJI NANTERRE » = affaire n°003 de 2022
        b = None if a else re.match(r"\s*(\d{2})[\s_-]+\d{2,4}\b", affaire)
        annee = int(a.group(1)) if a else (2000 + int(b.group(1)) if b else None)
        if annee is None and n_aff == 2:   # année donnée seulement par le dossier de rangement
            annee = int(_DOSSIER_ANNEE.match(normaliser(rel.parts[0]).strip()).group(1))
    m.annee = int(annee) if annee else None
    m.type_doc = type_document(chemin.name, texte, "/" + "/".join(rel.parts))
    n = normaliser(texte[:30000])
    act = fiche.get("activite") or fiche.get("activites")
    m.activites = ([act] if isinstance(act, str) else list(act)) if act else _detecter(ACTIVITES, n, 3)
    nom = normaliser(affaire.replace("_", " "))
    m.type_ouvrage = fiche.get("type_ouvrage") or fiche.get("type") or (_detecter(TYPES_OUVRAGE, nom, 1) or _detecter(TYPES_OUVRAGE, n[:5000], 2) or [None])[0]
    m.resultat = fiche.get("resultat")
    if not m.resultat and len(rel.parts) > 1:
        # Un dossier « Rejet » (lettre de rejet de l'acheteur) dans l'affaire : offre non retenue.
        if any(re.match(r"rejet|non retenu", normaliser(d.name)) for d in dossier_affaire.iterdir() if d.is_dir()):
            m.resultat = "perdu"
    if m.type_doc == "memoire":
        if "valide" in fiche:
            m.valide = bool(fiche["valide"])
        else:
            m.valide = bool(re.search(motif_valides, normaliser(str(rel)), re.I)) if motif_valides else None
    return m
