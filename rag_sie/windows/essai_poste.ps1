# Essai du RAG sur un échantillon d'archives SIE, sur un ordinateur portable Windows.
# Lancer dans PowerShell, depuis le dossier du code (celui qui contient rag_sie\) :
#     powershell -ExecutionPolicy Bypass -File rag_sie\windows\essai_poste.ps1 -Echantillon "C:\...\Archives_echantillon"
# avec, si vous l'avez rempli, le fichier de questions :  -Questions "C:\...\questions_test.csv"
#
# Ce que fait le script :
#   1. crée %USERPROFILE%\sie_rag_essai (environnement Python, index) ; rien n'est écrit dans l'échantillon ;
#   2. installe les dépendances (la première fois : 10 à 20 minutes, environ 3 Go avec le modèle bge-m3) ;
#   3. demande la clé OpenAI de SIE, gardée en mémoire le temps du script, jamais écrite sur le disque ;
#   4. indexe l'échantillon (archives 2022 à 2026) ;
#   5. écrit rapport_essai.txt : des comptes et des scores, aucun extrait de document. Relire avant de l'envoyer.
#
# Prérequis : Python 3.12 (python.org, cocher « Add python.exe to PATH »).
# -SansModele : recherche simplifiée sans le modèle bge-m3 (plus rapide à installer, résultats moins bons).
# -SansIA     : ne teste pas l'appel à OpenAI.

param(
    [Parameter(Mandatory = $true)][string]$Echantillon,
    [string]$Questions = "",
    [switch]$SansModele,
    [switch]$SansIA
)

$ErrorActionPreference = "Stop"
$code = Split-Path -Parent (Split-Path -Parent (Split-Path -Parent $PSCommandPath))   # dossier qui contient rag_sie\
$racine = Join-Path $env:USERPROFILE "sie_rag_essai"
$venv = Join-Path $racine ".venv"
$py = Join-Path $venv "Scripts\python.exe"

if (-not (Test-Path $Echantillon)) { throw "Dossier introuvable : $Echantillon" }
New-Item -ItemType Directory -Force -Path $racine | Out-Null

Write-Host "1/4 Environnement Python dans $racine"
if (-not (Test-Path $py)) {
    if (Get-Command py -ErrorAction SilentlyContinue) { py -3.12 -m venv $venv } else { python -m venv $venv }
}
& $py -m pip install --quiet --upgrade pip
& $py -m pip install --quiet -r (Join-Path $code "rag_sie\requirements.txt")
if (-not $SansModele) {
    Write-Host "   modèle de recherche par le sens (bge-m3) : téléchargement long la première fois"
    & $py -m pip install --quiet --index-url https://download.pytorch.org/whl/cpu torch
    & $py -m pip install --quiet "sentence-transformers>=3.0"
}

Write-Host "2/4 Réglages de l'essai"
$env:PYTHONPATH = $code
$env:SIE_RAG_ARCHIVES = $Echantillon
$env:SIE_RAG_DONNEES = Join-Path $racine "donnees"
$env:SIE_RAG_ENCODEUR = $(if ($SansModele) { "hachage" } else { "bge-m3" })
$env:SIE_RAG_DROITS = "ouverts"
$env:SIE_RAG_ANNEES = "2022-2026"
$env:SIE_DOCLING = "0"
if ($SansIA) {
    $env:SIE_LLM = "aucun"
} else {
    $cle = Read-Host "Clé OpenAI de SIE (elle ne s'affiche pas et n'est enregistrée nulle part)" -AsSecureString
    $env:OPENAI_API_KEY = [Runtime.InteropServices.Marshal]::PtrToStringAuto([Runtime.InteropServices.Marshal]::SecureStringToBSTR($cle))
    $env:SIE_LLM = "openai"
    $env:SIE_LLM_EXTERNE_AUTORISE = "oui"
}

try {
    Write-Host "3/4 Indexation de l'échantillon (quelques minutes à une heure selon le volume)"
    Push-Location $racine
    & $py -m rag_sie synchroniser
    Write-Host "4/4 Rapport"
    $rapport = Join-Path $racine "rapport_essai.txt"
    if ($Questions) { & $py -m rag_sie diagnostic --jeu $Questions --sortie $rapport }
    else { & $py -m rag_sie diagnostic --sortie $rapport }
    Write-Host ""
    Write-Host "Rapport : $rapport (à relire avant de le transmettre)"
    Start-Process notepad.exe $rapport
} finally {
    Pop-Location
    Remove-Item Env:OPENAI_API_KEY -ErrorAction SilentlyContinue
}
