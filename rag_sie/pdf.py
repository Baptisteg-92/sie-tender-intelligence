"""Lecture et découpage des PDF, sans PyMuPDF (licence AGPL écartée le 26/11/2026).

    lire_pdf(chemin)        -> [(n° de page, texte, ocr?)], remarque
    nb_pages(chemin)        -> nombre de pages
    extraire_pages(...)     -> nouveau PDF avec les seules pages choisies

Lecture : Docling (licence MIT) en priorité, qui repère titres et tableaux et fait l'OCR des scans (Tesseract, fra).
Si Docling n'est pas installé ou échoue sur un fichier, on se rabat sur pypdfium2 (Apache / BSD) pour le texte
natif, et Tesseract en ligne de commande pour les pages scannées. SIE_DOCLING=0 force la lecture rapide
(utile pour les essais : Docling est nettement plus lent sur processeur).
"""
from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
from pathlib import Path

_CONVERTISSEUR = None


def _docling():
    """Convertisseur Docling, créé une seule fois (chargement des modèles coûteux). None si indisponible."""
    global _CONVERTISSEUR
    if _CONVERTISSEUR is not None or os.getenv("SIE_DOCLING", "1") == "0":
        return _CONVERTISSEUR or None
    try:
        from docling.datamodel.base_models import InputFormat
        from docling.datamodel.pipeline_options import PdfPipelineOptions
        from docling.document_converter import DocumentConverter, PdfFormatOption
    except ImportError:
        return None
    options = PdfPipelineOptions()
    options.do_ocr = True
    options.do_table_structure = True
    if shutil.which("tesseract"):
        try:
            from docling.datamodel.pipeline_options import TesseractCliOcrOptions
            options.ocr_options = TesseractCliOcrOptions(lang=["fra"])
        except ImportError:
            pass
    _CONVERTISSEUR = DocumentConverter(format_options={InputFormat.PDF: PdfFormatOption(pipeline_options=options)})
    return _CONVERTISSEUR


def _par_docling(chemin: Path) -> list[tuple[int, str, bool]] | None:
    conv = _docling()
    if conv is None:
        return None
    try:
        doc = conv.convert(str(chemin)).document
        n = doc.num_pages() if callable(getattr(doc, "num_pages", None)) else len(getattr(doc, "pages", {}) or {})
        pages = [(i, doc.export_to_markdown(page_no=i), False) for i in range(1, n + 1)]
    except Exception:
        return None
    return pages if any(t.strip() for _, t, _ in pages) else None


def _texte_page(page) -> str:
    tp = page.get_textpage()
    try:
        texte = tp.get_text_bounded() if hasattr(tp, "get_text_bounded") else tp.get_text_range()
        return texte.replace("\r\n", "\n").replace("\r", "\n")  # pdfium rend des fins de ligne Windows
    finally:
        tp.close()


def _tesseract() -> str | None:
    exe = shutil.which("tesseract")
    if exe:
        return exe
    for p in (r"C:\Program Files\Tesseract-OCR\tesseract.exe", r"C:\Program Files (x86)\Tesseract-OCR\tesseract.exe"):
        if Path(p).exists():
            return p
    return None


_OCR_PRET: bool | None = None


def ocr_disponible() -> bool:
    """Tesseract est installé avec la langue française (et l'OCR n'est pas coupé par SIE_RAG_OCR=0).
    Le dossier des langues peut être désigné par la variable TESSDATA_PREFIX, que Tesseract lit lui-même."""
    global _OCR_PRET
    if os.getenv("SIE_RAG_OCR", "1") == "0":
        return False
    if _OCR_PRET is None:
        exe = _tesseract()
        try:
            r = subprocess.run([exe, "--list-langs"], capture_output=True, text=True, timeout=30) if exe else None
            _OCR_PRET = bool(r) and "fra" in (r.stdout + r.stderr).split()
        except (OSError, subprocess.SubprocessError):
            _OCR_PRET = False
    return _OCR_PRET


def _ocr_image(image) -> tuple[str, str | None]:
    """(texte lu, panne). Une page sans texte rend ("", None) ; une panne technique (Tesseract en erreur,
    fichier de langue abîmé, bibliothèque absente) rend ("", message) pour qu'elle apparaisse dans le rapport."""
    try:
        with tempfile.TemporaryDirectory() as d:
            png = Path(d) / "page.png"
            image.save(png)
            r = subprocess.run([_tesseract(), str(png), "stdout", "-l", "fra"], capture_output=True, text=True,
                               encoding="utf-8", errors="replace", timeout=180)
        if r.returncode != 0:
            fin = [l.strip() for l in (r.stderr or "").splitlines() if l.strip()]
            detail = " / ".join(dict.fromkeys([fin[0][:160], fin[-1][:160]])) if fin else ""
            return "", f"Tesseract a rendu le code {r.returncode}" + (f" : {detail}" if detail else "")
        return r.stdout, None
    except Exception as e:
        return "", f"{type(e).__name__} {str(e)[:160]}".strip()


def _ocr(page) -> tuple[str | None, str | None]:
    """(texte de la page par OCR, panne). Texte None si l'OCR n'est pas disponible, « "" » si la page n'a rien donné."""
    if not ocr_disponible():
        return None, None
    try:
        image = page.render(scale=300 / 72).to_pil()
    except Exception as e:  # Pillow absent, page illisible
        return "", f"{type(e).__name__} {str(e)[:160]}".strip()
    return _ocr_image(image)


_ESSAI_OCR: str | None = None


def essai_ocr() -> str:
    """Essai réel de l'OCR sur une image fabriquée : « OK », « non disponible » ou « ÉCHEC : raison ».
    `ocr_disponible` vérifie seulement que Tesseract et le français sont installés ; ceci vérifie qu'une page est lue."""
    global _ESSAI_OCR
    if _ESSAI_OCR is None:
        _ESSAI_OCR = _essai_ocr()
    return _ESSAI_OCR


def _essai_ocr() -> str:
    if not ocr_disponible():
        return "non disponible"
    try:
        from PIL import Image, ImageDraw, ImageFont
    except ImportError:
        return "ÉCHEC : bibliothèque Pillow absente (pip install pillow)"
    image = Image.new("RGB", (1200, 300), "white")
    try:
        police = ImageFont.load_default(size=64)
    except TypeError:  # anciennes versions de Pillow : petite police, image agrandie ensuite
        police = ImageFont.load_default()
    ImageDraw.Draw(image).text((60, 100), "Essai de lecture", font=police, fill="black")
    if getattr(police, "size", 0) != 64:
        image = image.crop((40, 90, 340, 130)).resize((1800, 240))
    texte, panne = _ocr_image(image)
    if panne:
        return f"ÉCHEC : {panne}"
    return "OK" if "lecture" in texte.lower() else f"ÉCHEC : texte non reconnu ({texte.strip()[:40]!r})"


def _pages_ocr_max() -> int:
    """SIE_RAG_OCR_PAGES_MAX : nombre de pages scannées lues par document (0 = toutes, réglage par défaut).
    Utile pour un essai sur un poste : l'OCR prend plusieurs secondes par page."""
    try:
        return max(0, int(os.getenv("SIE_RAG_OCR_PAGES_MAX", "0")))
    except ValueError:
        return 0


def _entree_pdfium(chemin):
    """Ce que l'on donne à pdfium : le chemin, ou le contenu du fichier quand le chemin porte le préfixe Windows
    des chemins longs (pdfium ne le comprend pas ; Python, lui, sait lire le fichier)."""
    texte = str(chemin)
    return Path(texte).read_bytes() if texte.startswith("\\\\?\\") else texte


def _par_pdfium(chemin: Path) -> tuple[list[tuple[int, str, bool]], str | None]:
    import pypdfium2 as pdfium

    pages, remarque, lues_ocr, limite = [], None, 0, _pages_ocr_max()
    pannes, panne = 0, None
    pdf = pdfium.PdfDocument(_entree_pdfium(chemin))
    try:
        for i in range(len(pdf)):
            page = pdf[i]
            texte, ocr = _texte_page(page), False
            if len(texte.strip()) < 20:
                if limite and lues_ocr >= limite:
                    remarque = f"OCR limité aux {limite} premières pages scannées (SIE_RAG_OCR_PAGES_MAX)."
                else:
                    lu, erreur = _ocr(page)
                    lues_ocr += 1
                    if lu is None:
                        remarque = "Pages scannées sans texte : OCR non disponible (installer Tesseract avec la langue fra)."
                    elif erreur:
                        pannes, panne = pannes + 1, erreur
                    elif lu.strip():
                        texte, ocr = lu, True
            pages.append((i + 1, texte, ocr))
            page.close()
    finally:
        pdf.close()
    if pannes:  # une panne n'est pas une page vide : elle doit se voir, sinon les scans disparaissent sans bruit
        remarque = f"OCR en échec sur {pannes} page(s) : {panne}"
    return _sans_entetes(pages), remarque


def _sans_entetes(pages: list[tuple[int, str, bool]]) -> list[tuple[int, str, bool]]:
    """Retire les lignes d'en-tête et de pied de page : celles qui reviennent sur au moins la moitié des pages
    (numéros de page neutralisés). Elles polluent la recherche et sont prises pour des titres."""
    import re
    from collections import Counter

    if len(pages) < 4:
        return pages
    cle = lambda l: re.sub(r"\d+", "#", " ".join(l.split()).lower())  # noqa: E731
    vues: Counter = Counter()
    for _, texte, _ in pages:
        vues.update({cle(l) for l in texte.splitlines() if len(l.strip()) >= 4})
    repetees = {k for k, n in vues.items() if n >= max(3, len(pages) / 2)}
    if not repetees:
        return pages
    return [(n, "\n".join(l for l in t.splitlines() if cle(l) not in repetees), o) for n, t, o in pages]


def lire_pdf(chemin: str | Path) -> tuple[list[tuple[int, str, bool]], str | None]:
    chemin = Path(chemin)
    pages = _par_docling(chemin)
    if pages is not None:
        return pages, None
    return _par_pdfium(chemin)


def nb_pages(chemin: str | Path) -> int:
    import pypdfium2 as pdfium

    pdf = pdfium.PdfDocument(_entree_pdfium(chemin))
    try:
        return len(pdf)
    finally:
        pdf.close()


def extraire_pages(source: str | Path, plages: list[tuple[int, int]], sortie: str | Path) -> Path:
    """Nouveau PDF ne contenant que les plages choisies (numéros à partir de 1), dans l'ordre donné."""
    import pypdfium2 as pdfium

    src = pdfium.PdfDocument(str(source))
    dst = pdfium.PdfDocument.new()
    try:
        for debut, fin in plages:
            dst.import_pages(src, list(range(debut - 1, min(fin, len(src)))), index=len(dst))
        dst.save(str(sortie))
    finally:
        dst.close()
        src.close()
    return Path(sortie)
