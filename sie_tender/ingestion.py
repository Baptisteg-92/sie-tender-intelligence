"""Import d'un DCE : lecture des fichiers, OCR si besoin, classement des pièces."""
from __future__ import annotations

import hashlib
import re
import shutil
import tempfile
import zipfile
from pathlib import Path

from .models import Page, Piece, TypePiece
from .texte import nettoyer, normaliser

EXTENSIONS_TEXTE = {".pdf", ".docx", ".txt", ".md", ".xlsx", ".xlsm", ".doc", ".xls", ".rtf", ".odt", ".ods"}
EXTENSIONS_PLANS = {".dwg", ".dxf", ".png", ".jpg", ".jpeg", ".tif", ".tiff"}

# Mots repérés dans le nom de fichier puis, à défaut, dans la première page.
_INDICES_TYPE: list[tuple[TypePiece, list[str]]] = [
    # Acheteur privé : la « lettre de consultation » tient lieu de règlement.
    (TypePiece.RC, [r"\brc\b|\brpao\b|lettre (?:de )?consultation", "reglement de (la )?consultation"]),
    (TypePiece.CCAP, [r"\bccap\b", "cahier des clauses administratives particulieres"]),
    (TypePiece.CCTP, [r"\bcctp\b", "cahier des clauses techniques particulieres"]),
    (TypePiece.AE, [r"\bae\b", "acte d'engagement"]),
    (TypePiece.DPGF, [r"\bdpgf\b", "decomposition du prix global"]),
    (TypePiece.BPU, [r"\bbpu\b", r"\bdqe\b", "bordereau des prix"]),
    (TypePiece.PLAN, [r"\bplan(s)?\b", "synoptique"]),
]

_LOT = re.compile(r"\b(?:macro[\s-]*)?lot\s*(?:n\s*[°o]?\s*)?(\d{1,2})\b|\bml\s*(\d)\b", re.IGNORECASE)
# Annexes et notices génériques (DUME, DC1/DC2, signature électronique) : jamais RC/CCAP/AE, ni source d'exigences.
# Le cadre de réponse technique (CRT) et la trame de mémoire sont des annexes à remplir, pas le règlement.
_ANNEXE_NOM = re.compile(r"^annexe\b|\bannexe \d+ (?:au|du) |note explicative|\bdume\b|signature electronique|\bdc[1-4]\b"
                         r"|\bcrt\b|cadre (?:de )?reponse|trame (?:du |de )?memoire|^memoire technique$")
_PARASITES = re.compile(r"^(?:thumbs\.db|desktop\.ini|\.ds_store)$|\.(?:log|tmp|bak|lnk|ini)$", re.IGNORECASE)


def piece_generique(nom_fichier: str) -> bool:
    """Notice ou formulaire administratif standard (DUME, DC1/DC2, signature électronique...)."""
    return bool(re.search(r"note explicative|\bdume\b|signature electronique|\bdc[1-4]\b",
                          normaliser(Path(nom_fichier).stem.replace("_", " ").replace("-", " "))))


def indices_type(nom_fichier: str, premiere_page: str = "") -> tuple[TypePiece | None, TypePiece | None]:
    """Type suggéré par le nom du fichier, et type suggéré par la page de garde (None si rien trouvé)."""
    nom = normaliser(Path(nom_fichier).stem.replace("_", " ").replace("-", " "))
    if _ANNEXE_NOM.search(nom):
        return TypePiece.ANNEXE, None
    par_nom = next((t for t, motifs in _INDICES_TYPE if any(re.search(m, nom) for m in motifs)), None)
    debut = normaliser(premiere_page[:1500])
    meilleur: tuple[int, TypePiece] | None = None
    for t, motifs in _INDICES_TYPE:
        for m in motifs[1:]:
            r = re.search(m, debut)
            if r and (meilleur is None or r.start() < meilleur[0]):
                meilleur = (r.start(), t)
    return par_nom, (meilleur[1] if meilleur else None)


def type_de_piece(nom_fichier: str, premiere_page: str = "") -> TypePiece:
    nom = normaliser(Path(nom_fichier).stem.replace("_", " ").replace("-", " "))
    if _ANNEXE_NOM.search(nom):
        return TypePiece.ANNEXE
    for t, motifs in _INDICES_TYPE:
        if any(re.search(m, nom) for m in motifs):
            return t
    # Dans le contenu, on retient l'intitulé complet qui apparaît le plus tôt
    # (un CCTP cite souvent le RC plus bas dans sa page de garde).
    debut = normaliser(premiere_page[:1500])
    meilleur: tuple[int, TypePiece] | None = None
    for t, motifs in _INDICES_TYPE:
        for m in motifs[1:]:
            r = re.search(m, debut)
            if r and (meilleur is None or r.start() < meilleur[0]):
                meilleur = (r.start(), t)
    if meilleur:
        return meilleur[1]
    return TypePiece.ANNEXE if debut else TypePiece.AUTRE


def lot_de_piece(nom_fichier: str, type_piece: TypePiece) -> str | None:
    """Numéro de lot d'une pièce d'après son nom (CCTP_lot03.pdf -> "3")."""
    if type_piece in (TypePiece.RC, TypePiece.CCAP):
        return None
    m = _LOT.search(Path(nom_fichier).stem.replace("_", " ").replace("-", " "))
    return str(int(m.group(1) or m.group(2))) if m else None


def _lire_pdf(chemin: Path) -> tuple[list[Page], str | None]:
    from .pdf import lire_pdf

    lues, remarque = lire_pdf(chemin)
    return [Page(numero=n, texte=nettoyer(t), ocr=ocr) for n, t, ocr in lues], remarque


def _lire_docx(chemin: Path) -> list[Page]:
    import docx

    d = docx.Document(str(chemin))
    lignes = [p.text for p in d.paragraphs]
    for table in d.tables:
        for row in table.rows:
            lignes.append(" | ".join(c.text.strip() for c in row.cells))
    # Word n'a pas de pages fiables : on découpe par blocs de 60 lignes.
    pages = []
    for i in range(0, max(len(lignes), 1), 60):
        pages.append(Page(numero=i // 60 + 1, texte=nettoyer("\n".join(lignes[i:i + 60]))))
    return pages


def _lire_xlsx(chemin: Path) -> list[Page]:
    from openpyxl import load_workbook

    wb = load_workbook(chemin, read_only=True, data_only=True)
    pages = []
    try:
        for i, ws in enumerate(wb.worksheets, start=1):
            lignes = []
            for row in ws.iter_rows(values_only=True):
                cellules = [str(c) for c in row if c is not None]
                if cellules:
                    lignes.append(" | ".join(cellules))
            pages.append(Page(numero=i, texte=f"[Feuille {ws.title}]\n" + "\n".join(lignes)))
    finally:
        wb.close()  # sinon Windows refuse d'effacer le fichier converti depuis un ancien .xls (fichier encore ouvert)
    return pages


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


_REGLAGES_LO = """<?xml version="1.0" encoding="UTF-8"?>
<oor:items xmlns:oor="http://openoffice.org/2001/registry" xmlns:xs="http://www.w3.org/2001/XMLSchema" xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance">
<item oor:path="/org.openoffice.Office.Common/Save/Document"><prop oor:name="LoadPrinter" oor:op="fuse"><value>false</value></prop></item>
</oor:items>
"""


def _profil_libreoffice() -> Path:
    """Profil LibreOffice réservé à l'outil : pas de conflit avec un LibreOffice ouvert par l'utilisateur, et
    l'imprimante enregistrée dans chaque document n'est pas rechargée."""
    base = Path(tempfile.gettempdir()) / "sie_libreoffice_profil"
    reglages = base / "user" / "registrymodifications.xcu"
    if not reglages.exists():
        reglages.parent.mkdir(parents=True, exist_ok=True)
        reglages.write_text(_REGLAGES_LO, encoding="utf-8")
    return base


def convertir_ancien_format(chemin: Path, dossier: Path) -> Path | None:
    """Convertit un .doc/.xls/.rtf/.odt en .docx/.xlsx dans `dossier`. None si LibreOffice est absent ou échoue.

    LibreOffice est lancé sans aucune imprimante (ni celle par défaut de Windows, ni la liste) : sinon une
    imprimante réseau injoignable fait apparaître « Attente de la connexion de l'imprimante » à chaque fichier."""
    import os
    import subprocess

    exe = _soffice()
    if not exe:
        return None
    cible = _ANCIENS[chemin.suffix.lower()]
    commande = [exe, "--headless", "--norestore", "--nolockcheck", "--convert-to", cible, "--outdir", str(dossier), str(chemin)]
    try:
        commande.insert(1, f"-env:UserInstallation={_profil_libreoffice().resolve().as_uri()}")
    except OSError:
        pass  # dossier de profil non inscriptible : profil habituel de LibreOffice
    env = {**os.environ, "SAL_DISABLE_PRINTERLIST": "1", "SAL_DISABLE_DEFAULTPRINTER": "1"}
    try:
        proc = subprocess.Popen(commande, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, env=env)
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


def _lire_xls(chemin: Path) -> list[Page] | None:
    """Ancien Excel lu directement (bibliothèque xlrd), sans LibreOffice. None si xlrd est absent ou échoue."""
    try:
        import xlrd
    except ImportError:
        return None
    try:
        wb = xlrd.open_workbook(str(chemin), on_demand=True)
    except Exception:
        return None
    pages = []
    try:
        for i, nom in enumerate(wb.sheet_names(), start=1):
            ws = wb.sheet_by_name(nom)
            lignes = []
            for r in range(ws.nrows):
                cellules = [_cellule_xls(c, wb.datemode) for c in ws.row(r) if c.ctype not in (0, 6)]
                if cellules:
                    lignes.append(" | ".join(cellules))
            pages.append(Page(numero=i, texte=f"[Feuille {nom}]\n" + "\n".join(lignes)))
            wb.unload_sheet(nom)
    except Exception:
        return None
    finally:
        wb.release_resources()
    return pages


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


def lire_fichier(chemin: Path) -> Piece:
    ext = chemin.suffix.lower()
    piece = Piece(fichier=chemin.name)
    if ext in EXTENSIONS_PLANS:
        piece.type = TypePiece.PLAN
        piece.lisible = False
        piece.remarque = "Plan stocké sans lecture (métrés faits par le bureau d'études)."
        piece.lot = lot_de_piece(chemin.name, piece.type)
        return piece
    try:
        if ext == ".pdf":
            piece.pages, piece.remarque = _lire_pdf(chemin)
        elif ext == ".docx":
            piece.pages = _lire_docx(chemin)
        elif ext in (".xlsx", ".xlsm"):
            piece.pages = _lire_xlsx(chemin)
        elif ext in (".txt", ".md"):
            piece.pages = [Page(numero=1, texte=nettoyer(chemin.read_text(encoding="utf-8", errors="replace")))]
        elif ext == ".xls" and (directes := _lire_xls(chemin)) is not None:
            piece.pages = directes
        elif ext in _ANCIENS:
            with tempfile.TemporaryDirectory(prefix="conv_") as d:
                converti = convertir_ancien_format(chemin, Path(d))
                if converti is None:
                    piece.lisible = False
                    piece.remarque = (f"Ancien format {ext} : installer LibreOffice (gratuit) pour qu'il soit lu, "
                                      "ou l'ouvrir et l'enregistrer en .docx / .xlsx.")
                elif converti.suffix == ".docx":
                    piece.pages = _lire_docx(converti)
                else:
                    piece.pages = _lire_xlsx(converti)
        else:
            piece.lisible = False
            piece.remarque = f"Format {ext or 'inconnu'} non lu."
    except Exception as e:  # fichier endommagé, protégé par mot de passe, mal nommé... : on continue avec les autres
        piece.pages, piece.lisible = [], False
        piece.remarque = f"Fichier illisible ({type(e).__name__}) : endommagé ou protégé par mot de passe, à ouvrir à la main."
    piece.nb_pages = len(piece.pages)
    premiere = piece.pages[0].texte if piece.pages else ""
    piece.type = type_de_piece(chemin.name, premiere)
    if piece.type == TypePiece.PLAN and ext == ".pdf":
        # Les plans PDF n'ont pas vocation à être lus : on les garde mais on ne les analyse pas.
        piece.lisible = False
        piece.remarque = "Plan stocké sans lecture."
    if piece.lisible and not any(p.texte.strip() for p in piece.pages):
        piece.lisible = False
        piece.remarque = piece.remarque or "Aucun texte extrait."
    piece.lot = lot_de_piece(chemin.name, piece.type)
    return piece


def _extraire_zips_imbriques(racine: Path, profondeur: int = 3) -> None:
    """Décompresse sur place les zips contenus dans le DCE (fréquent : un zip par lot)."""
    for _ in range(profondeur):
        zips = [z for z in racine.rglob("*") if z.is_file() and z.suffix.lower() == ".zip" and not (z.parent / (z.stem + "_zip")).exists()]
        if not zips:
            return
        for z in zips:
            cible = z.parent / (z.stem + "_zip")
            try:
                with zipfile.ZipFile(z) as f:
                    f.extractall(cible)
            except (zipfile.BadZipFile, OSError):
                cible.mkdir(exist_ok=True)


def importer_dce(chemin: str | Path, avancement=None) -> list[Piece]:
    """Lit un dossier ou une archive ZIP de DCE et renvoie ses pièces classées.

    avancement(fraction, message), facultatif : appelé avant chaque fichier (fraction entre 0 et 1).
    """
    chemin = Path(chemin)
    tmp = None
    if chemin.is_file() and chemin.suffix.lower() == ".zip":
        tmp = Path(tempfile.mkdtemp(prefix="dce_"))
        with zipfile.ZipFile(chemin) as z:
            z.extractall(tmp)
        racine = tmp
    elif chemin.is_dir():
        racine = chemin
        if any(z.suffix.lower() == ".zip" for z in chemin.rglob("*.[zZ][iI][pP]")):
            # zips imbriqués : on travaille sur une copie pour ne rien écrire dans le dossier de l'utilisateur
            tmp = Path(tempfile.mkdtemp(prefix="dce_"))
            racine = Path(shutil.copytree(chemin, tmp / chemin.name))
    elif chemin.is_file():
        return [lire_fichier(chemin)]
    else:
        raise FileNotFoundError(chemin)
    try:
        _extraire_zips_imbriques(racine)
        fichiers = sorted(p for p in racine.rglob("*") if p.is_file() and p.suffix.lower() != ".zip"
                          and not p.name.startswith((".", "~$")) and not _PARASITES.search(p.name))
        pieces, vus = [], {}
        for i, f in enumerate(fichiers):
            if avancement:
                avancement(i / max(len(fichiers), 1), f"Lecture des pièces : {i + 1}/{len(fichiers)} ({f.name})")
            contenu = f.read_bytes()
            if not contenu:
                pieces.append(Piece(fichier=f.name, lisible=False, remarque="Fichier vide (0 octet) : à redemander à l'acheteur.",
                                    type=type_de_piece(f.name)))
                continue
            empreinte = hashlib.sha1(contenu).hexdigest()
            if empreinte in vus:  # même fichier présent deux fois (zip dans le zip, copie) : lu une seule fois
                continue
            vus[empreinte] = f.name
            pieces.append(lire_fichier(f))
        return pieces
    finally:
        if tmp is not None:
            shutil.rmtree(tmp, ignore_errors=True)
