@echo off
rem Installation de SIE Tender Intelligence sur le serveur : relance en administrateur si besoin.
net session >nul 2>&1
if errorlevel 1 (
  powershell -NoProfile -Command "Start-Process -Verb RunAs -FilePath '%~f0'"
  exit /b
)
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0installer_sie.ps1"
pause
