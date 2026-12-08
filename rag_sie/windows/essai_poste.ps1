# Essai du RAG sur un échantillon d'archives SIE, sur un ordinateur Windows (avec Internet).
# Le plus simple : double-cliquer sur LANCER_ESSAI.bat. Sinon, dans PowerShell :
#     powershell -ExecutionPolicy Bypass -File rag_sie\windows\essai_poste.ps1 -Echantillon "C:\...\archives"
#         [-Questions "C:\...\questions_test.csv"] [-FichierCle "C:\...\cle_openai.txt"] [-Sortie "C:\...\resultats"]
#
# Ce que fait le script :
#   1. crée %LOCALAPPDATA%\sie_rag_essai (environnement Python, modèle, index) ; rien n'est écrit dans l'échantillon ;
#   2. installe les dépendances (la première fois : 10 à 20 minutes, environ 3 Go avec le modèle bge-m3) ;
#   3. lit la clé OpenAI de SIE dans -FichierCle, ou la demande ; elle reste en mémoire le temps du script ;
#   4. indexe l'échantillon (archives 2022 à 2026) ;
#   5. écrit dans -Sortie : rapport_essai.txt (comptes et scores) et, avec la clé, deux brouillons de section
#      rédigés par OpenAI à partir des passages trouvés (seuls ces passages sont envoyés, jamais de prix).
#
# Prérequis : Python 3.10 ou plus (python.org ou Anaconda).
# -SansModele : recherche simplifiée sans le modèle bge-m3.   -SansIA : pas d'appel à OpenAI.

param(
    [Parameter(Mandatory = $true)][string]$Echantillon,
    [string]$Questions = "",
    [string]$FichierCle = "",
    [string]$Sortie = "",
    [switch]$SansModele,
    [switch]$SansIA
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

Write-Host "1/5 Environnement Python dans $racine"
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

Write-Host "2/5 Réglages de l'essai"
$env:PYTHONPATH = $code
$env:PYTHONUTF8 = "1"
$env:PYTHONIOENCODING = "utf-8"
$env:SIE_RAG_ARCHIVES = $Echantillon
$env:SIE_RAG_DONNEES = Join-Path $racine $(if ($SansModele) { "donnees_hachage" } else { "donnees" })
$env:SIE_RAG_ENCODEUR = $(if ($SansModele) { "hachage" } else { "bge-m3" })
$env:SIE_RAG_DROITS = "ouverts"
$env:SIE_RAG_ANNEES = "2022-2026"
$env:SIE_DOCLING = "0"
if ($SansIA) {
    $env:SIE_LLM = "aucun"
} else {
    if ($FichierCle -and (Test-Path $FichierCle)) {
        $env:OPENAI_API_KEY = (Get-Content -Raw $FichierCle).Trim()
    } else {
        $cle = Read-Host "Clé OpenAI de SIE (elle ne s'affiche pas et n'est enregistrée nulle part)" -AsSecureString
        $env:OPENAI_API_KEY = [Runtime.InteropServices.Marshal]::PtrToStringAuto([Runtime.InteropServices.Marshal]::SecureStringToBSTR($cle))
    }
    $env:SIE_LLM = "openai"
    $env:SIE_LLM_EXTERNE_AUTORISE = "oui"
}

$ErrorActionPreference = "Continue"
try {
    Write-Host "3/5 Indexation de l'échantillon (le modèle de recherche, 2 Go, est téléchargé la première fois)"
    Push-Location $racine
    & $py -m rag_sie synchroniser
    Write-Host "4/5 Rapport"
    $rapport = Join-Path $Sortie "rapport_essai.txt"
    if ($Questions -and (Test-Path $Questions)) { & $py -m rag_sie diagnostic --jeu $Questions --sortie $rapport }
    else { & $py -m rag_sie diagnostic --sortie $rapport }
    if (-not $SansIA) {
        Write-Host "5/5 Deux brouillons de section rédigés par OpenAI"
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
}
