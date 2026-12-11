# Installation de SIE Tender Intelligence sur le serveur de SIE (Windows Server 2025).
# Installe côte à côte :
#   - l'application du groupe 2 (ce que voient les utilisateurs, dans leur navigateur, port 8000) ;
#   - le moteur d'archives du groupe 1 (recherche dans les archives et rédaction, port 8600, interne au serveur).
# Une seule clé OpenAI, celle du compte de SIE, est demandée et sert aux deux.
#
# Lancement : double-clic sur INSTALLER_SIE.bat (demande les droits d'administrateur).
# Le script peut être relancé : il ne supprime rien et garde les réglages déjà saisis.

param(
    [string]$Racine = "",
    [string]$CodeGroupe2 = "",          # dossier du code du groupe 2 déjà copié ; vide = téléchargé depuis GitHub
    [int]$PortAppli = 8000,
    [int]$PortMoteur = 8600
)

$ErrorActionPreference = "Stop"
[Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
$depot = Split-Path -Parent (Split-Path -Parent $PSCommandPath)      # dossier qui contient rag_sie\
$URL_GROUPE2 = "https://github.com/samiguessoum/SIE-Tender-AI/archive/refs/heads/main.zip"

function Titre($t) { Write-Host ""; Write-Host "== $t" -ForegroundColor Cyan }
function Oui($q) { (Read-Host "$q (o/n)") -match "^[oOyY]" }
function Demander($q, $defaut) {
    $r = Read-Host "$q [$defaut]"
    if ([string]::IsNullOrWhiteSpace($r)) { $defaut } else { $r.Trim() }
}
function Jeton { -join ((48..57) + (65..90) + (97..122) | Get-Random -Count 48 | ForEach-Object { [char]$_ }) }
function Ecrire($chemin, $lignes) { [IO.File]::WriteAllLines($chemin, [string[]]$lignes, (New-Object Text.UTF8Encoding($false))) }   # sans BOM, lu par cmd
function Ecrire-Si-Absent($chemin, $lignes) {
    if (Test-Path $chemin) { Write-Host "   $chemin existe déjà : gardé tel quel"; return $false }
    Ecrire $chemin $lignes
    return $true
}
function Restreindre($chemin, $compte) {
    icacls $chemin /inheritance:r /grant:r "*S-1-5-32-544:(F)" "*S-1-5-18:(F)" "${compte}:(R)" | Out-Null
}
function Verifier($etape) {
    # Une commande externe (pip, python) qui échoue n'arrête pas PowerShell : on le fait ici, avec un message clair.
    if ($LASTEXITCODE -ne 0) { throw "Échec : $etape (code $LASTEXITCODE). Vérifier l'accès internet du serveur puis relancer." }
}
function Trouver-Python {
    foreach ($v in @("3.12", "3.11")) {
        try { $p = & py "-$v" -c "import sys; print(sys.executable)" 2>$null; if ($LASTEXITCODE -eq 0 -and $p) { return $p.Trim() } } catch {}
    }
    return $null
}

# ---------------------------------------------------------------------------- 1. Questions
Titre "1/8 Quelques questions"
if (-not $Racine) { $Racine = Demander "Dossier d'installation" ($(if (Test-Path "D:\") { "D:\SIE" } else { "C:\SIE" })) }
$moteur = Join-Path $Racine "moteur"; $appli = Join-Path $Racine "application"; $secrets = Join-Path $Racine "secrets"
$fichierCle = Join-Path $secrets "openai.env"
$confMoteur = Join-Path $moteur "configuration.env"; $confAppli = Join-Path $appli "configuration.env"

Write-Host "Les archives d'affaires (sur le Synology), en chemin réseau, par exemple \\SYNOLOGY\Affaires"
$archives = Demander "Chemin des archives" "\\SYNOLOGY\Affaires"
if (-not (Test-Path $archives)) { Write-Host "   attention : $archives n'est pas accessible depuis cette session" -ForegroundColor Yellow }

Write-Host "Compte Windows sous lequel les deux programmes tourneront. Il doit pouvoir lire les archives."
$cred = Get-Credential -Message "Compte de service (ex. SIE\svc-tender) et son mot de passe"
$compte = $cred.UserName

$cleOpenAI = $null
if (-not (Test-Path $fichierCle)) {
    $s = Read-Host "Clé OpenAI du compte de SIE (sk-...), elle ne s'affiche pas" -AsSecureString
    $cleOpenAI = [Runtime.InteropServices.Marshal]::PtrToStringAuto([Runtime.InteropServices.Marshal]::SecureStringToBSTR($s))
}

$ldap = $false
if (-not (Test-Path $confAppli)) {
    Write-Host "Connexion des utilisateurs : 1 = comptes Windows de SIE (annuaire), 2 = comptes créés dans l'outil (pour un premier essai)"
    $ldap = (Demander "Choix" "1") -eq "1"
    if ($ldap) {
        $domaine = Demander "Domaine Windows" "sie.local"
        $dc = Demander "Contrôleur de domaine (LDAPS)" "ldaps://dc1.$domaine"
        $base = ($domaine.Split(".") | ForEach-Object { "DC=$_" }) -join ","
        $gAdmin = Demander "Groupe Windows des administrateurs de l'outil" "SIE-Tender-Admin"
        $gCharge = Demander "Groupe Windows des chargés d'affaires" "SIE-Tender-Charge"
        $gLecture = Demander "Groupe Windows en lecture seule" "SIE-Tender-Lecture"
        $ca = Demander "Certificat de l'autorité interne pour LDAPS (fichier .pem, vide si aucun)" ""
    }
}

# ---------------------------------------------------------------------------- 2. Logiciels nécessaires
Titre "2/8 Logiciels nécessaires (Python, lecture des scans, anciens fichiers Office)"
$winget = [bool](Get-Command winget -ErrorAction SilentlyContinue)
$python = Trouver-Python
if (-not $python) {
    if (-not $winget) { throw "Python 3.12 est absent et winget aussi : installer Python 3.12 depuis python.org (pour tous les utilisateurs), puis relancer." }
    winget install --id Python.Python.3.12 -e --scope machine --source winget --accept-package-agreements --accept-source-agreements
    $env:PATH = [Environment]::GetEnvironmentVariable("PATH", "Machine") + ";" + $env:PATH
    $python = Trouver-Python
    if (-not $python) { throw "Python vient d'être installé : fermer cette fenêtre et relancer INSTALLER_SIE.bat." }
}
Write-Host "   Python : $python"
$tessDir = "C:\Program Files\Tesseract-OCR"
if (-not (Test-Path "$tessDir\tesseract.exe") -and $winget -and (Oui "   Installer Tesseract (lecture des documents scannés, logiciel libre) ?")) {
    winget install --id UB-Mannheim.TesseractOCR -e --source winget --accept-package-agreements --accept-source-agreements
}
$tessdata = Join-Path $Racine "outils\tessdata"
if (Test-Path "$tessDir\tesseract.exe") {
    New-Item -ItemType Directory -Force -Path $tessdata | Out-Null
    Copy-Item "$tessDir\tessdata\*.traineddata" $tessdata -ErrorAction SilentlyContinue
    if (-not (Test-Path "$tessdata\fra.traineddata")) {
        Invoke-WebRequest -UseBasicParsing -Uri "https://github.com/tesseract-ocr/tessdata_fast/raw/main/fra.traineddata" -OutFile "$tessdata\fra.traineddata"
    }
    Write-Host "   Tesseract : prêt, avec le français"
} else { Write-Host "   Tesseract absent : les documents scannés ne seront pas lus" -ForegroundColor Yellow }
if (-not (Test-Path "C:\Program Files\LibreOffice\program\soffice.exe") -and $winget -and (Oui "   Installer LibreOffice (anciens .doc et .xls, logiciel libre, 350 Mo) ?")) {
    winget install --id TheDocumentFoundation.LibreOffice -e --source winget --accept-package-agreements --accept-source-agreements
}

# ---------------------------------------------------------------------------- 3. Dossiers et clé OpenAI
Titre "3/8 Dossiers et clé OpenAI"
foreach ($d in @($Racine, $moteur, $appli, $secrets, "$moteur\code", "$moteur\donnees", "$moteur\modeles", "$appli\donnees", "$Racine\journaux")) {
    New-Item -ItemType Directory -Force -Path $d | Out-Null
}
if ($cleOpenAI) { Ecrire $fichierCle @("# Clé du compte OpenAI de SIE, lue par l'application et par le moteur", "OPENAI_API_KEY=$cleOpenAI") }
Restreindre $fichierCle $compte
# Le compte de service écrit dans les dossiers de données et de journaux
foreach ($d in @("$moteur\donnees", "$moteur\modeles", "$appli\donnees", "$Racine\journaux")) { icacls $d /grant "${compte}:(OI)(CI)M" | Out-Null }

# ---------------------------------------------------------------------------- 4. Moteur d'archives (groupe 1)
Titre "4/8 Moteur d'archives (plusieurs minutes)"
Copy-Item -Recurse -Force (Join-Path $depot "rag_sie") "$moteur\code"
if (-not (Test-Path "$moteur\.venv\Scripts\python.exe")) { & $python -m venv "$moteur\.venv" }
$pyM = "$moteur\.venv\Scripts\python.exe"
& $pyM -m pip install --upgrade pip --quiet
& $pyM -m pip install -r "$moteur\code\rag_sie\requirements.txt" --quiet; Verifier "installation des bibliothèques du moteur"
& $pyM -m pip install --index-url https://download.pytorch.org/whl/cpu torch --quiet; Verifier "installation de PyTorch"
& $pyM -m pip install "sentence-transformers>=3.0" pywin32 --quiet; Verifier "installation de sentence-transformers"
# Modèle de recherche (bge-m3, environ 2 Go) copié une fois dans le dossier du moteur : le service le lit ensuite
# sur le disque, sans dépendre du profil du compte de service ni d'internet.
if (-not (Test-Path "$moteur\modeles\bge-m3")) {
    Write-Host "   téléchargement du modèle de recherche (plusieurs minutes)"
    Push-Location "$moteur\code"; & $pyM -m rag_sie.modeles "$moteur\modeles"; $code = $LASTEXITCODE; Pop-Location
    $LASTEXITCODE = $code; Verifier "téléchargement du modèle de recherche"
}
$jeton = Jeton
$nouveau = Ecrire-Si-Absent $confMoteur @(
    "# Réglages du moteur d'archives (la clé OpenAI est dans $fichierCle)",
    "SIE_RAG_ARCHIVES=$archives",
    "SIE_RAG_DONNEES=$moteur\donnees",
    "SIE_RAG_MODELES=$moteur\modeles",
    "SIE_RAG_ENCODEUR=bge-m3",
    # Droits Windows des fichiers d'archives appliqués à chaque utilisateur : seulement avec les comptes Windows.
    # Avec des comptes créés dans l'outil, l'application ne connaît aucun groupe Windows : le filtre cacherait
    # presque toutes les archives. Tous les utilisateurs de l'outil voient alors toutes les archives indexées.
    "SIE_RAG_DROITS=$(if ($ldap) { 'auto' } else { 'ouverts' })",
    "SIE_RAG_ANNEES=2022-2026",
    "SIE_RAG_JETON=$jeton",
    "SIE_RAG_GROUPES_ADMIN=$(if ($ldap) { $gAdmin } else { '' })",
    "SIE_RAG_HEURE_SYNCHRO=02:00",
    "SIE_LLM=openai",
    "SIE_LLM_EXTERNE_AUTORISE=oui",
    "# SIE_OPENAI_URL=https://eu.api.openai.com/v1",
    "TESSDATA_PREFIX=$tessdata")
if (-not $nouveau) { $jeton = ((Get-Content $confMoteur) -match "^SIE_RAG_JETON=" | Select-Object -First 1) -replace "^SIE_RAG_JETON=", "" }
Restreindre $confMoteur $compte

# ---------------------------------------------------------------------------- 5. Application (groupe 2)
Titre "5/8 Application du groupe 2 (plusieurs minutes)"
$codeAppli = "$appli\code"
if (-not (Test-Path "$codeAppli\server.py")) {
    if ($CodeGroupe2) { Copy-Item -Recurse -Force $CodeGroupe2 $codeAppli }
    else {
        $zip = Join-Path $env:TEMP "sie-tender-ai.zip"; $tmp = Join-Path $env:TEMP "sie-tender-ai"
        Invoke-WebRequest -UseBasicParsing -Uri $URL_GROUPE2 -OutFile $zip
        if (Test-Path $tmp) { Remove-Item -Recurse -Force $tmp }
        Expand-Archive $zip $tmp
        Move-Item (Get-ChildItem $tmp -Directory | Select-Object -First 1).FullName $codeAppli
    }
} else { Write-Host "   code déjà présent : gardé (pour le mettre à jour, remplacer $codeAppli)" }
if (-not (Test-Path "$appli\.venv\Scripts\python.exe")) { & $python -m venv "$appli\.venv" }
$pyA = "$appli\.venv\Scripts\python.exe"
& $pyA -m pip install --upgrade pip --quiet
& $pyA -m pip install -r "$codeAppli\requirements.txt" "ldap3>=2.9,<3" --quiet; Verifier "installation des bibliothèques de l'application"
$lignesAppli = @(
    "# Réglages de l'application (la clé OpenAI est dans $fichierCle)",
    "SIE_DATA_DIR=$appli\donnees",
    "SIE_RAG_URL=http://127.0.0.1:$PortMoteur",
    "SIE_RAG_JETON=$jeton")
if ($ldap) {
    $lignesAppli += @("SIE_AUTH=ldap", "SIE_LDAP_URL=$dc", "SIE_LDAP_DOMAINE=$domaine", "SIE_LDAP_BASE=$base", "SIE_LDAP_CA=$ca",
                      "SIE_GROUPE_ADMIN=$gAdmin", "SIE_GROUPE_CHARGE=$gCharge", "SIE_GROUPE_LECTURE=$gLecture")
} else { $lignesAppli += "SIE_AUTH=locale" }
$nouvelleAppli = Ecrire-Si-Absent $confAppli $lignesAppli
Restreindre $confAppli $compte

# ---------------------------------------------------------------------------- 6. Lanceurs
Titre "6/8 Lanceurs"
# Chaque lanceur lit la clé puis ses réglages (lignes CLÉ=valeur), et démarre son programme.
$charge = "for %%F in (`"$fichierCle`" `"%CONF%`") do for /f `"usebackq eol=# tokens=1,* delims==`" %%a in (%%F) do set `"%%a=%%b`""
# Les deux lanceurs relancent leur programme 30 s après un arrêt imprévu : le planificateur de Windows ne le fait
# pas quand le programme s'arrête en erreur après avoir démarré. (ping sert de pause : « timeout » refuse de
# tourner sans fenêtre.)
Set-Content "$moteur\demarrer.cmd" -Encoding ASCII -Value @(
    "@echo off", "chcp 65001 >nul", "set `"CONF=$confMoteur`"", $charge,
    "set `"PATH=$tessDir;C:\Program Files\LibreOffice\program;%PATH%`"", "cd /d `"$moteur\code`"", ":debut",
    "`"$pyM`" -m rag_sie servir --hote 127.0.0.1 --port $PortMoteur >> `"$Racine\journaux\moteur.log`" 2>&1",
    "echo %date% %time% arret du moteur, relance dans 30 s >> `"$Racine\journaux\moteur.log`"", "ping -n 31 127.0.0.1 >nul", "goto debut")
Set-Content "$moteur\lire_archives.cmd" -Encoding ASCII -Value @(
    "@echo off", "chcp 65001 >nul", "set `"CONF=$confMoteur`"", $charge,
    "set `"PATH=$tessDir;C:\Program Files\LibreOffice\program;%PATH%`"", "cd /d `"$moteur\code`"",
    "`"$pyM`" -m rag_sie synchroniser >> `"$Racine\journaux\lecture_archives.log`" 2>&1")
Set-Content "$appli\demarrer.cmd" -Encoding ASCII -Value @(
    "@echo off", "chcp 65001 >nul", "set `"CONF=$confAppli`"", $charge, "cd /d `"$codeAppli`"", ":debut",
    "`"$pyA`" -m uvicorn server:app --host 0.0.0.0 --port $PortAppli >> `"$Racine\journaux\application.log`" 2>&1",
    "echo %date% %time% arret de l'application, relance dans 30 s >> `"$Racine\journaux\application.log`"", "ping -n 31 127.0.0.1 >nul", "goto debut")
Set-Content "$appli\creer_compte.cmd" -Encoding ASCII -Value @(
    "@echo off", "chcp 65001 >nul", "set `"CONF=$confAppli`"", $charge, "cd /d `"$codeAppli`"",
    "set /p ID=Identifiant du compte : ", "set /p ROLE=Role (admin, charge, lecture) : ",
    "`"$pyA`" outils\compte_local.py %ID% --role %ROLE%", "pause")

# ---------------------------------------------------------------------------- 7. Démarrage avec Windows
Titre "7/8 Démarrage automatique avec Windows et pare-feu"
# Chemins de plus de 260 caractères (fréquents dans les archives d'affaires) lisibles par Python.
Set-ItemProperty -Path "HKLM:\SYSTEM\CurrentControlSet\Control\FileSystem" -Name LongPathsEnabled -Value 1 -Type DWord
# Relance du script (mise à jour) : arrêter les anciens programmes, sinon ils gardent le port et l'ancien code.
foreach ($t in @("SIE moteur d'archives", "SIE application")) { Stop-ScheduledTask -TaskName $t -ErrorAction SilentlyContinue }
Get-CimInstance Win32_Process -Filter "Name='python.exe'" | Where-Object { $_.CommandLine -match "rag_sie servir|uvicorn server:app" } |
    ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }
$mdp = $cred.GetNetworkCredential().Password
$toujours = New-ScheduledTaskSettingsSet -ExecutionTimeLimit ([TimeSpan]::Zero) -RestartCount 999 -RestartInterval (New-TimeSpan -Minutes 1)
foreach ($t in @(@("SIE moteur d'archives", "$moteur\demarrer.cmd"), @("SIE application", "$appli\demarrer.cmd"))) {
    Register-ScheduledTask -Force -TaskName $t[0] -Settings $toujours -Trigger (New-ScheduledTaskTrigger -AtStartup) `
        -Action (New-ScheduledTaskAction -Execute "cmd.exe" -Argument "/c `"$($t[1])`"") -User $compte -Password $mdp | Out-Null
    Stop-ScheduledTask -TaskName $t[0] -ErrorAction SilentlyContinue
    Start-ScheduledTask -TaskName $t[0]
}
$unique = New-ScheduledTaskSettingsSet -ExecutionTimeLimit (New-TimeSpan -Hours 72)
Register-ScheduledTask -Force -TaskName "SIE lecture complète des archives" -Settings $unique `
    -Trigger (New-ScheduledTaskTrigger -Once -At (Get-Date).AddYears(10)) `
    -Action (New-ScheduledTaskAction -Execute "cmd.exe" -Argument "/c `"$moteur\lire_archives.cmd`"") -User $compte -Password $mdp | Out-Null
if (-not (Get-NetFirewallRule -DisplayName "SIE application" -ErrorAction SilentlyContinue)) {
    New-NetFirewallRule -DisplayName "SIE application" -Direction Inbound -Protocol TCP -LocalPort $PortAppli -RemoteAddress LocalSubnet -Action Allow | Out-Null
}
Write-Host "   port $PortAppli ouvert au réseau local ; le moteur ($PortMoteur) reste fermé à l'extérieur du serveur"

# ---------------------------------------------------------------------------- 8. Vérifications
Titre "8/8 Vérifications"
if ($nouvelleAppli -and -not $ldap) {
    Write-Host "   Création du premier compte administrateur de l'outil"
    & cmd /c "`"$appli\creer_compte.cmd`""
}
Start-Sleep -Seconds 25
foreach ($u in @("http://127.0.0.1:$PortMoteur/health", "http://127.0.0.1:$PortAppli/api/health")) {
    try { Invoke-WebRequest -UseBasicParsing -TimeoutSec 10 $u | Out-Null; Write-Host "   OK  $u" -ForegroundColor Green }
    catch { Write-Host "   pas de réponse  $u  (voir $Racine\journaux)" -ForegroundColor Yellow }
}
if (Oui "Lancer maintenant la première lecture complète des archives (plusieurs heures, en arrière-plan) ?") {
    Start-ScheduledTask -TaskName "SIE lecture complète des archives"
    Write-Host "   lancée : suivi dans $Racine\journaux\lecture_archives.log"
}
Write-Host ""
Write-Host "Terminé. Adresse à donner aux utilisateurs : http://$($env:COMPUTERNAME):$PortAppli" -ForegroundColor Green
Write-Host "Ensuite, le moteur relit chaque nuit à 02:00 les archives nouvelles ou modifiées."
