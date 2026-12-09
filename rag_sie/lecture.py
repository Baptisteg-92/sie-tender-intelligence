"""Lecture des fichiers d'archive : texte par page, titres repérés, OCR des scans.

- PDF : Docling (titres, tableaux, OCR) s'il est installé, sinon pypdfium2 pour le texte natif et Tesseract
  (langue fra) pour les pages scannées. Voir pdf.py.
- Word (.docx) : paragraphes avec leurs styles de titre. Anciens .doc / .xls / .rtf / .odt : convertis
  en local par LibreOffice s'il est installé.
- Excel : une « page » par feuille, une ligne par rangée.
- Texte / Markdown : tel quel.

Tout est local : aucun service extérieur, aucune API d'OCR payante.
"""
from __future__ import annotations

import os
import shutil
from dataclasses import dataclass, field
from pathlib import Path

from .decoupage import lire_docx_titres
from .texte import nettoyer


@dataclass
class Lu:
    pages: list[tuple[int, str]] = field(default_factory=list)
    ocr: bool = False
    remarque: str | None = None

    @property
    def lisible(self) -> bool:
        return any(t.strip() for _, t in self.pages)


def _pdf(chemin: Path) -> Lu:
    from .pdf import lire_pdf

    lues, remarque = lire_pdf(chemin)
    return Lu([(n, nettoyer(t)) for n, t, _ in lues], ocr=any(o for _, _, o in lues), remarque=remarque)


def _xlsx(chemin: Path) -> Lu:
    from openpyxl import load_workbook

    wb = load_workbook(chemin, read_only=True, data_only=True)
    lu = Lu()
    for i, ws in enumerate(wb.worksheets, start=1):
        lignes = [" | ".join(str(c) for c in row if c is not None) for row in ws.iter_rows(values_only=True)]
        lu.pages.append((i, f"# Feuille {ws.title}\n" + "\n".join(x for x in lignes if x)))
    return lu


# Anciens formats Office (.doc, .xls, .rtf, .odt) : convertis en local par LibreOffice (gratuit) s'il est installé.
_ANCIENS = {".doc": "docx", ".rtf": "docx", ".odt": "docx", ".xls": "xlsx", ".ods": "xlsx"}


def _soffice() -> str | None:
    for nom in ("soffice", "libreoffice"):
        if shutil.which(nom):
            return shutil.which(nom)
    for p in (r"C:\Program Files\LibreOffice\program\soffice.exe", r"C:\Program Files (x86)\LibreOffice\program\soffice.exe"):
        if Path(p).exists():
            return p
    return None


def conversion_disponible() -> bool:
    """LibreOffice est installé : les anciens .doc / .xls / .rtf / .odt peuvent être lus."""
    return _soffice() is not None


def convertir_ancien_format(chemin: Path, dossier: Path) -> Path | None:
    """Convertit un .doc/.xls/.rtf/.odt en .docx/.xlsx dans `dossier`. None si LibreOffice est absent ou échoue."""
    import subprocess

    exe = _soffice()
    if not exe:
        return None
    cible = _ANCIENS[chemin.suffix.lower()]
    try:
        subprocess.run([exe, "--headless", "--convert-to", cible, "--outdir", str(dossier), str(chemin)],
                       capture_output=True, timeout=180, check=False)
    except (OSError, subprocess.SubprocessError):
        return None
    sortie = dossier / f"{chemin.stem}.{cible}"
    return sortie if sortie.exists() else None


def lire(chemin: Path) -> Lu:
    ext = chemin.suffix.lower()
    if ext == ".pdf":
        return _pdf(chemin)
    if ext == ".docx":
        return Lu(lire_docx_titres(chemin))
    if ext in (".xlsx", ".xlsm"):
        return _xlsx(chemin)
    if ext in (".txt", ".md"):
        return Lu([(1, nettoyer(chemin.read_text(encoding="utf-8", errors="replace")))])
    if ext in _ANCIENS:
        import tempfile

        with tempfile.TemporaryDirectory(prefix="conv_") as d:
            converti = convertir_ancien_format(chemin, Path(d))
            if converti is None:
                if not conversion_disponible():
                    return Lu(remarque=f"ancien format {ext} : LibreOffice absent, fichier non lu")
                return Lu(remarque=f"ancien format {ext} : conversion par LibreOffice impossible, fichier non lu")
            return lire(converti)
    return Lu(remarque=f"format {ext or 'inconnu'} non lu")
