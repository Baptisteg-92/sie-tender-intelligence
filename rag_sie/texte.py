"""Petits outils texte (copiés ici pour que le paquet reste autonome)."""
from __future__ import annotations

import re
import unicodedata


def sans_accents(texte: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFD", texte) if unicodedata.category(c) != "Mn")


def normaliser(texte: str) -> str:
    """Minuscules, sans accents, espaces simples : sert aux comparaisons."""
    texte = sans_accents(texte).lower().replace("’", "'").replace(" ", " ")
    return re.sub(r"\s+", " ", texte).strip()


def empreinte_passage(texte: str) -> str:
    """Clé des paragraphes recopiés d'un mémoire à l'autre : début ET fin du texte. Le début seul confondait deux
    passages qui commencent par la même phrase type (« SIE est une entreprise d'électricité… ») puis divergent."""
    n = normaliser(texte)
    return n[:240] + "|" + n[-120:] if len(n) > 360 else n


def nettoyer(texte: str) -> str:
    texte = texte.replace(" ", " ").replace("’", "'")
    texte = re.sub(r"-\n(\w)", r"\1", texte)  # césures en fin de ligne
    return re.sub(r"[ \t]+", " ", texte)


MOTS_VIDES = set("""a au aux avec ce ces dans de des du elle en et eux il je la le les leur lui ma mais me meme mes moi mon
ne nos notre nous on ou par pas pour qu que qui sa se ses son sur ta te tes toi ton tu un une vos votre vous c d j l m n s t y
ete etre est sont sera seront ont avoir fait faire cette cet leurs tout tous toute toutes plus moins tres ainsi afin lors
entre sans sous chez dont donc car si""".split())


def jetons(texte: str) -> list[str]:
    """Mots utiles, sans accents, avec une racinisation légère (pluriels, suffixes courants)."""
    out = []
    for m in re.findall(r"[a-z0-9]+", normaliser(texte)):
        if m in MOTS_VIDES or len(m) < 2:
            continue
        for suf in ("ements", "ement", "ations", "ation", "ites", "ite", "eurs", "eur", "es", "s", "e"):
            if len(m) > len(suf) + 3 and m.endswith(suf):
                m = m[: -len(suf)]
                break
        out.append(m)
    return out


_NOMBRE = re.compile(r"(?<![\w.,])\d+(?:[ \u00a0\u202f]\d{3})*(?:[.,]\d+)?(?![\w])")


def _forme(n: str) -> str:
    return re.sub(r"[ \u00a0\u202f]", "", n).replace(",", ".")


def nombres_absents(texte: str, sources: list[str]) -> list[str]:
    """Nombres écrits par l'IA qu'on ne retrouve dans aucune source : signe d'un calcul ou d'une invention.

    Les numéros de 1 à 9 isolés (listes, « 2 lots »), les références de type [3] et la numérotation des titres
    en début de ligne, suivie d'une majuscule (« ### 1.2 Maintien du service », « 2.3. Déchets »), sont tolérés."""
    vus = {_forme(n) for src in sources for n in _NOMBRE.findall(src or "")}
    texte = re.sub(r"\[\d+\]", " ", texte)
    texte = re.sub(r"(?m)^[ \t]*(?:[#>*_-]+[ \t]*)*\d{1,2}(?:\.\d{1,2}){1,3}\.?(?=[ \t*_)/-]+[A-ZÀ-Ý])", " ", texte)
    out = []
    for n in _NOMBRE.findall(texte):
        f = _forme(n)
        if f in vus or (f.isdigit() and int(f) < 10) or f in out:
            continue
        out.append(f)
    return out
