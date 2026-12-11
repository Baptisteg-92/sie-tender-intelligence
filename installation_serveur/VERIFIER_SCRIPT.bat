@echo off
rem Relit le script d'installation sans rien installer ni modifier : signale seulement les erreurs d'ecriture.
powershell -NoProfile -Command "$e=$null; [void][System.Management.Automation.Language.Parser]::ParseFile('%~dp0installer_sie.ps1',[ref]$null,[ref]$e); if($e){$e|%%{Write-Host ('Ligne '+$_.Extent.StartLineNumber+' : '+$_.Message)}}else{Write-Host 'Script correct : aucune erreur.'}"
pause
