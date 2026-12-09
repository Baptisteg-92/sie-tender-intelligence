@echo off
rem Essai du RAG : double-cliquer. Les resultats arrivent dans Essai_RAG\resultats.
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0Essai_RAG\code\rag_sie\windows\essai_poste.ps1" -Echantillon "%~dp0Essai_RAG\archives" -Questions "%~dp0Essai_RAG\questions_test.csv" -FichierCle "%~dp0cle_openai.txt" -FichierCleAnthropic "%~dp0cle_anthropic.txt" -Sortie "%~dp0Essai_RAG\resultats"
echo.
echo Tu peux fermer cette fenetre.
pause
