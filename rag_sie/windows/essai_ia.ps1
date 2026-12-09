# Essai réel de l'IA aux trois nouveaux endroits, sur un ordinateur Windows (avec Internet).
# Le plus simple : double-cliquer sur LANCER_ESSAI_IA.bat, après avoir lancé une fois LANCER_ESSAI.bat
# (qui installe l'environnement Python et construit l'index des archives).
#
# Ce que fait le script, avec la clé lue dans cle_anthropic.txt (ou cle_openai.txt) :
#   1. lecture de dossiers de consultation : règles seules, puis avec l'IA en second lecteur (lecture_*.txt) ;
#   2. contrôle du mémoire remis à l'époque face aux critères de l'acheteur (controle_memoire_*.txt) ;
#   3. qualité de la recherche avec et sans tri des passages par l'IA, pour un modèle rapide et pour le modèle
#      principal (rapport_tri.txt) ;
#   4. un brouillon de section rédigé après tri, puis relu face aux exigences (brouillon_trie_relu.txt).
# Avec -Aveugle (LANCER_ESSAI_AVEUGLE.bat), une seule chose : rejouer un appel d'offres passé. Le mémoire rendu à
# l'époque est caché à l'outil, qui rédige les chapitres à partir des autres affaires ; le brouillon est ensuite
# comparé au mémoire réellement rendu (aveugle_*.txt). Avec en plus -Groupe2 DOSSIER (LANCER_ESSAI_AVEUGLE_GROUPE2.bat),
# c'est la méthode de rédaction du groupe 2 qui est rejouée dans les mêmes conditions (aveugle_groupe2_*.txt).
# Ce qui est envoyé à l'IA : des pages des dossiers de consultation, le texte des mémoires contrôlés, et des
# passages d'anciens mémoires. Jamais de prix ni de plan. Chaque envoi est inscrit dans journal_envois.jsonl.

param(
    [Parameter(Mandatory = $true)][string]$Echantillon,
    [Parameter(Mandatory = $true)][string]$Dce,
    [string]$Questions = "",
    [string]$FichierCle = "",
    [string]$FichierCleAnthropic = "",
    [string]$Sortie = "",
    [string]$Affaires = "",
    [string]$Analyses = "",
    [string]$Groupe2 = "",
    [switch]$Aveugle
)

$ErrorActionPreference = "Stop"
[Console]::OutputEncoding = [Text.Encoding]::UTF8
$code = Split-Path -Parent (Split-Path -Parent (Split-Path -Parent $PSCommandPath))
$racine = $null
foreach ($base in @($env:LOCALAPPDATA, $env:TEMP, $env:USERPROFILE)) {
    if (-not $base) { continue }
    $essai = Join-Path $base "sie_rag_essai"
    if (Test-Path (Join-Path $essai ".venv\Scripts\python.exe")) { $racine = $essai; break }
}
if (-not $racine) { throw "Environnement introuvable : lancer d'abord LANCER_ESSAI.bat, qui l'installe." }
$py = Join-Path $racine ".venv\Scripts\python.exe"
if (-not $Sortie) { $Sortie = Join-Path $racine $(if ($Aveugle) { "resultats_aveugle" } else { "resultats_ia" }) }
New-Item -ItemType Directory -Force -Path $Sortie | Out-Null

Write-Host $(if ($Aveugle) { "1/2 Préparation" } else { "1/5 Préparation" })
& $py -m pip install --quiet "rank-bm25>=0.2.2" "pydantic>=2.6" "xlrd>=2.0"
foreach ($p in @("$env:ProgramFiles\Tesseract-OCR", "${env:ProgramFiles(x86)}\Tesseract-OCR", "$env:LOCALAPPDATA\Programs\Tesseract-OCR")) {
    if (Test-Path (Join-Path $p "tesseract.exe")) { $env:PATH = "$p;$env:PATH"; break }
}
if (Test-Path (Join-Path $racine "tessdata\fra.traineddata")) { $env:TESSDATA_PREFIX = Join-Path $racine "tessdata" }
$env:PYTHONPATH = $code
$env:PYTHONUTF8 = "1"
$env:PYTHONIOENCODING = "utf-8"
$env:SIE_RAG_ARCHIVES = $Echantillon
$avecModele = Test-Path (Join-Path $racine "donnees\rag.sqlite")
$env:SIE_RAG_DONNEES = Join-Path $racine $(if ($avecModele) { "donnees" } else { "donnees_hachage" })
$env:SIE_RAG_ENCODEUR = $(if ($avecModele) { "bge-m3" } else { "hachage" })
$env:SIE_RAG_DROITS = "ouverts"
$env:SIE_RAG_ANNEES = "2022-2026"
$env:SIE_DOCLING = "0"
$env:SIE_RAG_OCR_PAGES_MAX = "10"
function Lire-Cle($fichier) {
    if ($fichier -and (Test-Path $fichier)) { return "$(Get-Content -Raw $fichier)".Trim() }
    return ""
}
$cleA = Lire-Cle $FichierCleAnthropic
$cleO = Lire-Cle $FichierCle
if ($cleA) { $env:ANTHROPIC_API_KEY = $cleA; $env:SIE_LLM = "anthropic"; $ia = "Claude (clé Anthropic)"; $tris = "anthropic:claude-haiku-5-5;anthropic:claude-sonnet-5-5" }
elseif ($cleO) { $env:OPENAI_API_KEY = $cleO; $env:SIE_LLM = "openai"; $ia = "OpenAI"; $tris = "openai:gpt-6-luna;openai:gpt-6.2-sol" }
else { throw "Aucune clé trouvée : créer cle_anthropic.txt (ou cle_openai.txt) à côté de LANCER_ESSAI_IA.bat." }
$cleA = $null; $cleO = $null
$env:SIE_LLM_EXTERNE_AUTORISE = "oui"
Write-Host "   IA : $ia"

$ErrorActionPreference = "Continue"
try {
    Push-Location $racine
    if ($Aveugle) {
        Write-Host "2/2 Essai à l'aveugle : lecture du dossier, rédaction sans le mémoire de l'affaire, comparaison (10 à 20 minutes)"
        $arguments = @((Join-Path $code "rag_sie\windows\essai_aveugle.py"), "--dce", $Dce, "--archives", $Echantillon, "--sortie", $Sortie)
        if ($Affaires) { $arguments += @("--affaires", $Affaires) }
        if ($Analyses -and (Test-Path $Analyses)) { $arguments += @("--analyses", $Analyses) }
        if ($Groupe2) { $arguments += @("--groupe2", $Groupe2) }
        & $py @arguments
        Write-Host ""
        Write-Host "Terminé. Résultats dans : $Sortie"
        return
    }
    Write-Host "2/5 Lecture des dossiers de consultation et contrôle des mémoires (plusieurs minutes par dossier)"
    if (Test-Path $Dce) {
        $arguments = @((Join-Path $code "rag_sie\windows\essai_ia.py"), "--dce", $Dce, "--archives", $Echantillon, "--sortie", $Sortie)
        if ($Affaires) { $arguments += @("--affaires", $Affaires) }
        & $py @arguments
    } else { Write-Host "   dossier introuvable : $Dce (étape sautée)" }
    Write-Host "3/5 Recherche avec et sans tri des passages par l'IA"
    $env:SIE_RAG_TRI_ESSAI = $tris
    $rapport = Join-Path $Sortie "rapport_tri.txt"
    if ($Questions -and (Test-Path $Questions)) { & $py -m rag_sie diagnostic --jeu $Questions --sortie $rapport }
    else { Write-Host "   pas de fichier de questions : étape sautée" }
    Write-Host "4/5 Brouillon rédigé après tri par l'IA, puis relu face aux exigences"
    $env:SIE_RAG_RECLASSEUR = "ia"
    & $py (Join-Path $code "rag_sie\windows\essai_brouillon.py") | Out-File -Encoding utf8 (Join-Path $Sortie "brouillon_trie_relu.txt")
    Write-Host "5/5 Journal des envois"
    $journal = Join-Path $env:SIE_RAG_DONNEES "journal_envois.jsonl"
    if (Test-Path $journal) { Copy-Item $journal (Join-Path $Sortie "journal_envois_recherche.jsonl") -Force }
    Write-Host ""
    Write-Host "Terminé. Résultats dans : $Sortie"
} finally {
    Pop-Location
    Remove-Item Env:OPENAI_API_KEY -ErrorAction SilentlyContinue
    Remove-Item Env:ANTHROPIC_API_KEY -ErrorAction SilentlyContinue
}
