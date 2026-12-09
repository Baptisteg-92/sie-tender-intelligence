@echo off
rem Essai de l'IA aux trois nouveaux endroits : double-cliquer. Les resultats arrivent dans Essai_RAG\resultats_ia.
rem A lancer apres LANCER_ESSAI.bat (qui installe l'environnement et construit l'index).
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0Essai_RAG\code\rag_sie\windows\essai_ia.ps1" -Echantillon "%~dp0Essai_RAG\archives" -Dce "%~dp0Essai_RAG\dce_test" -Questions "%~dp0Essai_RAG\questions_test.csv" -FichierCle "%~dp0cle_openai.txt" -FichierCleAnthropic "%~dp0cle_anthropic.txt" -Sortie "%~dp0Essai_RAG\resultats_ia"
echo.
echo Tu peux fermer cette fenetre.
pause
