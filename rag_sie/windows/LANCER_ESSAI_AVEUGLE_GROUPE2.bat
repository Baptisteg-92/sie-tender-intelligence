@echo off
rem Meme essai a l'aveugle que LANCER_ESSAI_AVEUGLE.bat, mais avec la methode de redaction du groupe 2 (leur recherche par
rem mots-cles, leurs extraits, leur consigne), la meme IA et la meme comparaison au memoire reellement rendu.
rem Double-cliquer. Resultat : Essai_RAG\resultats_aveugle\aveugle_groupe2_*.txt.
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0Essai_RAG\code\rag_sie\windows\essai_ia.ps1" -Aveugle -Groupe2 "%~dp0Essai_RAG\groupe2" -Echantillon "%~dp0Essai_RAG\archives" -Dce "%~dp0Essai_RAG\dce_test" -Affaires "25 015" -Analyses "%~dp0Essai_RAG\resultats_ia" -FichierCle "%~dp0cle_openai.txt" -FichierCleAnthropic "%~dp0cle_anthropic.txt" -Sortie "%~dp0Essai_RAG\resultats_aveugle"
echo.
echo Tu peux fermer cette fenetre.
pause
