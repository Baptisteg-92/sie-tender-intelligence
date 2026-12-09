@echo off
rem Essai a l'aveugle : on rejoue un appel d'offres passe. Le memoire rendu a l'epoque est cache a l'outil, qui redige
rem les chapitres a partir des autres affaires ; le brouillon est compare au memoire reellement rendu.
rem Double-cliquer. Les resultats arrivent dans Essai_RAG\resultats_aveugle. A lancer apres LANCER_ESSAI.bat.
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0Essai_RAG\code\rag_sie\windows\essai_ia.ps1" -Aveugle -Echantillon "%~dp0Essai_RAG\archives" -Dce "%~dp0Essai_RAG\dce_test" -Affaires "25 015" -Analyses "%~dp0Essai_RAG\resultats_ia" -FichierCle "%~dp0cle_openai.txt" -FichierCleAnthropic "%~dp0cle_anthropic.txt" -Sortie "%~dp0Essai_RAG\resultats_aveugle"
echo.
echo Tu peux fermer cette fenetre.
pause
