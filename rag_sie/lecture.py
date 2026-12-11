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


def prefixe_long(chemin: str, windows: bool | None = None) -> str:
    """Sous Windows, un fichier dont le chemin dépasse 260 caractères ne s'ouvre qu'avec le préfixe « \\\\?\\ »
    (« \\\\?\\UNC\\ » pour un partage réseau). Les archives rangées en sous-dossiers aux noms longs y arrivent vite."""
    windows = os.name == "nt" if windows is None else windows
    if not windows or len(chemin) < 248 or chemin.startswith("\\\\?\\"):
        return chemin
    if chemin.startswith("\\\\"):
        return "\\\\?\\UNC\\" + chemin[2:]
    return "\\\\?\\" + chemin


def chemin_long(chemin: Path) -> Path:
    if os.name != "nt":
        return chemin
    return Path(prefixe_long(os.path.abspath(str(chemin))))


def _pdf(chemin: Path) -> Lu:
    from .pdf import lire_pdf

    lues, remarque = lire_pdf(chemin)
    return Lu([(n, nettoyer(t)) for n, t, _ in lues], ocr=any(o for _, _, o in lues), remarque=remarque)


def _xlsx(chemin: Path) -> Lu:
    from openpyxl import load_workbook

    wb = load_workbook(chemin, read_only=True, data_only=True)
    lu = Lu()
    try:
        for i, ws in enumerate(wb.worksheets, start=1):
            lignes = [" | ".join(str(c) for c in row if c is not None) for row in ws.iter_rows(values_only=True)]
            lu.pages.append((i, f"# Feuille {ws.title}\n" + "\n".join(x for x in lignes if x)))
    finally:
        wb.close()  # sinon Windows refuse d'effacer le fichier converti depuis un ancien .xls (fichier encore ouvert)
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


_REGLAGES_LO = """<?xml version="1.0" encoding="UTF-8"?>
<oor:items xmlns:oor="http://openoffice.org/2001/registry" xmlns:xs="http://www.w3.org/2001/XMLSchema" xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance">
<item oor:path="/org.openoffice.Office.Common/Save/Document"><prop oor:name="LoadPrinter" oor:op="fuse"><value>false</value></prop></item>
</oor:items>
"""


def _profil_libreoffice() -> Path:
    """Profil LibreOffice réservé à l'outil : il n'entre pas en conflit avec un LibreOffice ouvert par l'utilisateur,
    et il ne recharge pas l'imprimante enregistrée dans chaque document (sinon Windows peut afficher une fenêtre
    « Attente de la connexion de l'imprimante » qui bloque la conversion quand cette imprimante est injoignable)."""
    import tempfile

    base = Path(os.getenv("SIE_RAG_DONNEES") or tempfile.gettempdir()) / "libreoffice_profil"
    reglages = base / "user" / "registrymodifications.xcu"
    if not reglages.exists():
        reglages.parent.mkdir(parents=True, exist_ok=True)
        reglages.write_text(_REGLAGES_LO, encoding="utf-8")
    return base


def _SANS_IMPRIMANTE() -> dict:
    """Environnement de LibreOffice sans aucune imprimante : il ne consulte ni l'imprimante par défaut de Windows
    ni la liste des imprimantes. Sans cela, une imprimante réseau injoignable (bureau, école) fait apparaître la
    fenêtre « Attente de la connexion de l'imprimante » à chaque fichier converti."""
    return {**os.environ, "SAL_DISABLE_PRINTERLIST": "1", "SAL_DISABLE_DEFAULTPRINTER": "1"}


def _xls(chemin: Path) -> Lu | None:
    """Ancien Excel lu directement (bibliothèque xlrd), sans passer par LibreOffice. None si xlrd est absent
    ou ne sait pas lire ce fichier : LibreOffice prend alors le relais."""
    try:
        import xlrd
    except ImportError:
        return None
    try:
        wb = xlrd.open_workbook(str(chemin), on_demand=True)
    except Exception:
        return None
    lu = Lu()
    try:
        for i, nom in enumerate(wb.sheet_names(), start=1):
            ws = wb.sheet_by_name(nom)
            lignes = [" | ".join(_cellule_xls(c, wb.datemode) for c in ws.row(r) if c.ctype not in (0, 6)) for r in range(ws.nrows)]
            lu.pages.append((i, f"# Feuille {nom}\n" + "\n".join(x for x in lignes if x)))
            wb.unload_sheet(nom)
    except Exception:
        return None
    finally:
        wb.release_resources()
    return lu


def _cellule_xls(c, datemode: int) -> str:
    if c.ctype == 2:  # nombre : 12.0 s'écrit 12, comme à l'écran
        return str(int(c.value)) if float(c.value).is_integer() else str(c.value)
    if c.ctype == 3:  # date
        try:
            import xlrd
            return xlrd.xldate_as_datetime(c.value, datemode).strftime("%d/%m/%Y")
        except Exception:
            return str(c.value)
    if c.ctype == 4:
        return "VRAI" if c.value else "FAUX"
    return str(c.value)


def convertir_ancien_format(chemin: Path, dossier: Path) -> Path | None:
    """Convertit un .doc/.xls/.rtf/.odt en .docx/.xlsx dans `dossier`. None si LibreOffice est absent ou échoue."""
    import subprocess

    exe = _soffice()
    if not exe:
        return None
    cible = _ANCIENS[chemin.suffix.lower()]
    if str(chemin).startswith("\\\\?\\"):  # chemin trop long pour LibreOffice : il travaille sur une copie au nom court
        copie = dossier / f"source{chemin.suffix.lower()}"
        try:
            shutil.copyfile(chemin, copie)
        except OSError:
            return None
        chemin = copie
    commande = [exe, "--headless", "--norestore", "--nolockcheck", "--convert-to", cible, "--outdir", str(dossier), str(chemin)]
    try:
        commande.insert(1, f"-env:UserInstallation={_profil_libreoffice().resolve().as_uri()}")
    except OSError:
        pass  # dossier de profil non inscriptible : profil habituel de LibreOffice
    try:
        proc = subprocess.Popen(commande, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, env=_SANS_IMPRIMANTE())
        try:
            proc.wait(timeout=180)
        except subprocess.TimeoutExpired:
            # Conversion bloquée (fenêtre en attente, fichier abîmé) : on arrête LibreOffice et ses processus fils.
            if os.name == "nt":
                subprocess.run(["taskkill", "/F", "/T", "/PID", str(proc.pid)], capture_output=True, check=False)
            proc.kill()
            proc.wait(timeout=30)
            return None
    except (OSError, subprocess.SubprocessError):
        return None
    sortie = dossier / f"{chemin.stem}.{cible}"
    return sortie if sortie.exists() else None


def _texte_brut(octets: bytes) -> str:
    """Fichier texte en UTF-8, sinon en Windows-1252 (anciens fichiers .txt enregistrés par le Bloc-notes)."""
    try:
        return octets.decode("utf-8-sig")
    except UnicodeDecodeError:
        return octets.decode("cp1252", errors="replace")


def lire(chemin: Path) -> Lu:
    chemin = chemin_long(chemin)
    ext = chemin.suffix.lower()
    if ext == ".pdf":
        return _pdf(chemin)
    if ext == ".docx":
        return Lu(lire_docx_titres(chemin))
    if ext in (".xlsx", ".xlsm"):
        return _xlsx(chemin)
    if ext in (".txt", ".md"):
        return Lu([(1, nettoyer(_texte_brut(chemin.read_bytes())))])
    if ext == ".xls":
        direct = _xls(chemin)
        if direct is not None:
            return direct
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
