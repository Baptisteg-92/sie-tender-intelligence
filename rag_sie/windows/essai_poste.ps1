# Essai du RAG sur un échantillon d'archives SIE, sur un ordinateur Windows (avec Internet).
# Le plus simple : double-cliquer sur LANCER_ESSAI.bat. Sinon, dans PowerShell :
#     powershell -ExecutionPolicy Bypass -File rag_sie\windows\essai_poste.ps1 -Echantillon "C:\...\archives"
#         [-Questions "C:\...\questions_test.csv"] [-Sortie "C:\...\resultats"]
#         [-FichierCleAnthropic "C:\...\cle_anthropic.txt"] [-FichierCle "C:\...\cle_openai.txt"]
#
# Ce que fait le script :
#   1. crée %LOCALAPPDATA%\sie_rag_essai (environnement Python, modèle, index) ; rien n'est écrit dans l'échantillon ;
#   2. propose d'installer les deux logiciels gratuits qui lisent les scans (Tesseract, avec le français) et les
#      anciens fichiers Word et Excel (LibreOffice), s'ils manquent ;
#   3. installe les dépendances Python (la première fois : 10 à 20 minutes, environ 3 Go avec le modèle bge-m3) ;
#   4. lit la clé de l'IA de rédaction dans un fichier : cle_anthropic.txt (Claude) en priorité, sinon cle_openai.txt.
#      La clé reste en mémoire le temps du script ;
#   5. indexe l'échantillon (archives 2022 à 2026). Un second lancement ne relit que les fichiers nouveaux, modifiés,
#      ou restés illisibles faute de logiciel ;
#   6. écrit dans -Sortie : rapport_essai.txt (comptes et scores) et, avec une clé, deux brouillons de section
#      rédigés par l'IA à partir des passages trouvés (seuls ces passages sont envoyés, jamais de prix).
#
# Prérequis : Python 3.10 ou plus (python.org ou Anaconda).
# -SansModele : recherche simplifiée sans le modèle bge-m3.   -SansIA : pas d'appel à l'IA de rédaction.
# -SansOutils : ne pas proposer l'installation de Tesseract et LibreOffice.
# -PagesOcrMax : nombre de pages scannées lues par document (10 par défaut pour l'essai ; 0 = toutes).

param(
    [Parameter(Mandatory = $true)][string]$Echantillon,
    [string]$Questions = "",
    [string]$FichierCle = "",
    [string]$FichierCleAnthropic = "",
    [string]$Sortie = "",
    [int]$PagesOcrMax = 10,
    [switch]$SansModele,
    [switch]$SansIA,
    [switch]$SansOutils
)

$ErrorActionPreference = "Stop"
[Console]::OutputEncoding = [Text.Encoding]::UTF8   # accents des sorties Python
$code = Split-Path -Parent (Split-Path -Parent (Split-Path -Parent $PSCommandPath))   # dossier qui contient rag_sie\
# Dossier de travail : le premier emplacement où Windows laisse écrire (le dossier utilisateur peut être protégé).
$racine = $null
foreach ($base in @($env:LOCALAPPDATA, $env:TEMP, $env:USERPROFILE)) {
    if (-not $base) { continue }
    $essai = Join-Path $base "sie_rag_essai"
    try { New-Item -ItemType Directory -Force -Path $essai -ErrorAction Stop | Out-Null; $racine = $essai; break } catch {}
}
if (-not $racine) { throw "Aucun dossier de travail accessible en écriture (LOCALAPPDATA, TEMP, dossier utilisateur)." }
$venv = Join-Path $racine ".venv"
$py = Join-Path $venv "Scripts\python.exe"
if (-not $Sortie) { $Sortie = $racine }

function Trouver-Python {
    $test = "import sys;print(sys.version_info[0]*100+sys.version_info[1])"
    $candidats = @("py -3.12", "py -3.11", "py -3.10", "py -3", "python",
                   "`"$env:USERPROFILE\miniconda3\python.exe`"", "`"$env:USERPROFILE\anaconda3\python.exe`"")
    foreach ($c in $candidats) {
        try {
            $v = Invoke-Expression "& $c -c `"$test`"" 2>$null
            if ($v -and ([int]"$v".Trim() -ge 310)) { return $c }
        } catch {}
    }
    return $null
}

if (-not (Test-Path $Echantillon)) { throw "Dossier introuvable : $Echantillon" }
try { New-Item -ItemType Directory -Force -Path $Sortie -ErrorAction Stop | Out-Null }
catch { Write-Host "   écriture refusée dans $Sortie : résultats dans $racine"; $Sortie = $racine }

function Trouver-Exe($nom, $chemins) {
    $c = Get-Command $nom -ErrorAction SilentlyContinue
    if ($c) { return $c.Source }
    foreach ($p in $chemins) { if (Test-Path $p) { return $p } }
    return $null
}
function Trouver-Tesseract { Trouver-Exe "tesseract" @("$env:ProgramFiles\Tesseract-OCR\tesseract.exe", "${env:ProgramFiles(x86)}\Tesseract-OCR\tesseract.exe", "$env:LOCALAPPDATA\Programs\Tesseract-OCR\tesseract.exe") }
function Trouver-LibreOffice { Trouver-Exe "soffice" @("$env:ProgramFiles\LibreOffice\program\soffice.exe", "${env:ProgramFiles(x86)}\LibreOffice\program\soffice.exe") }
function Francais-Present($exe) {
    $ErrorActionPreference = "Continue"   # certaines versions écrivent la liste sur la sortie d'erreur
    try { return [bool]((& $exe --list-langs 2>&1 | ForEach-Object { "$_".Trim() }) -contains "fra") } catch { return $false }
}

Write-Host "1/6 Logiciels de lecture (scans, anciens Word et Excel)"
$tess = Trouver-Tesseract
$lo = Trouver-LibreOffice
$manquants = @()
if (-not $tess) { $manquants += "Tesseract (lit les documents scannés)" }
if (-not $lo) { $manquants += "LibreOffice (lit les anciens fichiers .doc et .xls)" }
if ($manquants.Count -and -not $SansOutils) {
    Write-Host "   Il manque : $($manquants -join ' ; ')."
    Write-Host "   Ce sont des logiciels libres et gratuits. Les installer revient à accepter leurs licences,"
    Write-Host "   et Windows demandera de confirmer chaque installation."
    $rep = Read-Host "   Les installer maintenant ? (o = oui, autre touche = continuer sans)"
    if ($rep -match "^[oOyY]") {
        if (Get-Command winget -ErrorAction SilentlyContinue) {
            if (-not $tess) {
                Write-Host "   installation de Tesseract..."
                winget install --id UB-Mannheim.TesseractOCR -e --source winget --accept-package-agreements --accept-source-agreements
            }
            if (-not $lo) {
                Write-Host "   installation de LibreOffice (environ 350 Mo, quelques minutes)..."
                winget install --id TheDocumentFoundation.LibreOffice -e --source winget --accept-package-agreements --accept-source-agreements
            }
            $tess = Trouver-Tesseract
            $lo = Trouver-LibreOffice
        } else {
            Write-Host "   L'installateur de Windows (winget) est absent de ce poste. Installer à la main, puis relancer :"
            Write-Host "     Tesseract   : https://github.com/UB-Mannheim/tesseract/wiki"
            Write-Host "     LibreOffice : https://fr.libreoffice.org/download/telecharger-libreoffice/"
        }
    }
}
if ($tess) {
    $env:PATH = "$(Split-Path -Parent $tess);$env:PATH"
    if (-not (Francais-Present $tess)) {
        # L'installation standard n'apporte que l'anglais : on ajoute le français dans le dossier de travail,
        # sans toucher au dossier d'installation (qui demande les droits d'administrateur).
        $langues = Join-Path $racine "tessdata"
        New-Item -ItemType Directory -Force -Path $langues | Out-Null
        $origine = Join-Path (Split-Path -Parent $tess) "tessdata"
        if (Test-Path $origine) { Copy-Item (Join-Path $origine "*.traineddata") $langues -ErrorAction SilentlyContinue }
        $fra = Join-Path $langues "fra.traineddata"
        if (-not (Test-Path $fra)) {
            Write-Host "   téléchargement du français pour Tesseract (fichier officiel du projet, 1 Mo)"
            try {
                [Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
                Invoke-WebRequest -UseBasicParsing -Uri "https://github.com/tesseract-ocr/tessdata_fast/raw/main/fra.traineddata" -OutFile $fra
            } catch { Write-Host "   téléchargement impossible : $($_.Exception.Message)" }
        }
        $env:TESSDATA_PREFIX = $langues
        if (-not (Francais-Present $tess)) { $env:TESSDATA_PREFIX = $racine }   # anciennes versions : dossier parent
    }
    if (Francais-Present $tess) { Write-Host "   Tesseract : prêt, avec le français" }
    else { Write-Host "   Tesseract : installé mais sans le français, les scans ne seront pas lus" }
} else { Write-Host "   Tesseract : absent, les documents scannés ne seront pas lus" }
if ($lo) { Write-Host "   LibreOffice : prêt" } else { Write-Host "   LibreOffice : absent, les anciens .doc et .xls ne seront pas lus" }
$env:SIE_RAG_OCR_PAGES_MAX = "$PagesOcrMax"

Write-Host "2/6 Environnement Python dans $racine"
if (-not (Test-Path $py)) {
    $python = Trouver-Python
    if (-not $python) { throw "Python 3.10 ou plus est introuvable. L'installer depuis python.org (cocher 'Add python.exe to PATH'), puis relancer." }
    Write-Host "   Python trouvé : $python"
    Invoke-Expression "& $python -m venv `"$venv`""
}
Write-Host "   installation des dépendances (patience : 10 à 20 minutes la première fois)"
& $py -m pip install --quiet --upgrade pip
& $py -m pip install --quiet -r (Join-Path $code "rag_sie\requirements.txt")
if (-not $SansModele) {
    & $py -m pip install --quiet --index-url https://download.pytorch.org/whl/cpu torch
    & $py -m pip install --quiet "sentence-transformers>=3.0"
}

Write-Host "3/6 Réglages de l'essai"
$env:PYTHONPATH = $code
$env:PYTHONUTF8 = "1"
$env:PYTHONIOENCODING = "utf-8"
$env:SIE_RAG_ARCHIVES = $Echantillon
$env:SIE_RAG_DONNEES = Join-Path $racine $(if ($SansModele) { "donnees_hachage" } else { "donnees" })
$env:SIE_RAG_ENCODEUR = $(if ($SansModele) { "hachage" } else { "bge-m3" })
$env:SIE_RAG_DROITS = "ouverts"
$env:SIE_RAG_ANNEES = "2022-2026"
$env:SIE_DOCLING = "0"
function Lire-Cle($fichier) {
    if ($fichier -and (Test-Path $fichier)) { return "$(Get-Content -Raw $fichier)".Trim() }
    return ""
}
$ia = "aucune"
if (-not $SansIA) {
    $cleA = Lire-Cle $FichierCleAnthropic
    $cleO = Lire-Cle $FichierCle
    if (-not $cleA -and -not $cleO) {
        Write-Host "   Aucun fichier de clé trouvé (cle_anthropic.txt ou cle_openai.txt)."
        $saisie = Read-Host "   Coller une clé (elle ne s'affiche pas), ou Entrée pour continuer sans IA de rédaction" -AsSecureString
        $texte = [Runtime.InteropServices.Marshal]::PtrToStringAuto([Runtime.InteropServices.Marshal]::SecureStringToBSTR($saisie)).Trim()
        if ($texte -like "sk-ant-*") { $cleA = $texte } else { $cleO = $texte }
    }
    if ($cleA) { $env:ANTHROPIC_API_KEY = $cleA; $env:SIE_LLM = "anthropic"; $ia = "Claude (clé Anthropic)" }
    elseif ($cleO) { $env:OPENAI_API_KEY = $cleO; $env:SIE_LLM = "openai"; $ia = "OpenAI" }
    $cleA = $null; $cleO = $null; $texte = $null
}
if ($ia -eq "aucune") { $env:SIE_LLM = "aucun"; $SansIA = $true } else { $env:SIE_LLM_EXTERNE_AUTORISE = "oui" }
Write-Host "   IA de rédaction : $ia"

$ErrorActionPreference = "Continue"
try {
    Write-Host "4/6 Indexation de l'échantillon (le modèle de recherche, 2 Go, est téléchargé la première fois)"
    Push-Location $racine
    & $py -m rag_sie synchroniser
    Write-Host "5/6 Rapport"
    $rapport = Join-Path $Sortie "rapport_essai.txt"
    if ($Questions -and (Test-Path $Questions)) { & $py -m rag_sie diagnostic --jeu $Questions --sortie $rapport }
    else { & $py -m rag_sie diagnostic --sortie $rapport }
    if (-not $SansIA) {
        Write-Host "6/6 Deux brouillons de section rédigés par l'IA ($ia)"
        & $py -m rag_sie rediger "Gestion et tri des déchets de chantier" --objet "Travaux d'électricité et de SSI en site occupé" |
            Out-File -Encoding utf8 (Join-Path $Sortie "brouillon_dechets.txt")
        & $py -m rag_sie rediger "Méthodologie d'exécution des travaux en site occupé" --objet "Remplacement d'un SSI dans un bâtiment recevant du public" |
            Out-File -Encoding utf8 (Join-Path $Sortie "brouillon_site_occupe.txt")
    }
    Write-Host ""
    Write-Host "Terminé. Résultats dans : $Sortie"
} finally {
    Pop-Location
    Remove-Item Env:OPENAI_API_KEY -ErrorAction SilentlyContinue
    Remove-Item Env:ANTHROPIC_API_KEY -ErrorAction SilentlyContinue
}
