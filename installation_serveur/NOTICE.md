# Installer SIE Tender Intelligence sur le serveur de SIE

**Ce que l'on obtient.** Un outil web interne. Rien à installer sur les postes : les employés ouvrent
`http://<nom-du-serveur>:8000` dans leur navigateur, depuis le réseau de SIE.

Deux programmes tournent sur le serveur et démarrent seuls avec Windows :
- **l'application** du groupe 2, ce que voient les utilisateurs (port 8000, ouvert au réseau local seulement) ;
- **le moteur d'archives** du groupe 1, qui cherche dans les anciens mémoires et rédige avec OpenAI
  (port 8600, invisible depuis les postes).

## À préparer avec l'informaticien de SIE (avant le jour J)

1. **Un compte Windows de service** (par exemple `SIE\svc-tender`) avec son mot de passe, qui peut **lire** les
   archives sur le Synology. Il n'a besoin d'aucun autre droit.
2. **Le chemin réseau des archives**, par exemple `\\SYNOLOGY\Affaires`.
3. **La clé OpenAI du compte de SIE** (avec son plafond mensuel). Elle est saisie une fois et ne s'affiche pas.
4. **L'accès internet du serveur** vers `api.openai.com`, `pypi.org`, `github.com`, `huggingface.co`
   et `download.pytorch.org` (pour l'installation et le modèle de recherche).
5. Pour la connexion avec les comptes Windows : le nom du domaine, le contrôleur de domaine en LDAPS, et trois
   groupes (administrateurs, chargés d'affaires, lecture seule). Sinon, on démarre avec des comptes créés dans
   l'outil, et on passe aux comptes Windows plus tard.
6. Un disque avec **au moins 30 Go libres** (logiciels, modèle, index des archives 2022-2026).

## Le jour de l'installation (environ 1 heure, puis la lecture des archives tourne seule)

1. Copier le dossier du dépôt sur le serveur (par exemple dans `D:\SIE\installation`).
2. Double-cliquer sur `installation_serveur\INSTALLER_SIE.bat` et accepter la demande d'administrateur.
3. Répondre aux questions : dossier d'installation, chemin des archives, compte de service, clé OpenAI,
   mode de connexion. Accepter Tesseract (lecture des scans) et LibreOffice (anciens fichiers Office).
4. En fin de script : créer le premier compte administrateur si demandé, puis lancer la **première lecture
   des archives** (plusieurs heures, en arrière-plan ; suivi dans `D:\SIE\journaux\lecture_archives.log`).
5. Ouvrir `http://<nom-du-serveur>:8000` depuis un poste et se connecter.

Le script peut être relancé sans risque : il garde les réglages et ne supprime rien.

## Ensuite

- Chaque nuit à 2 h, le moteur relit les archives nouvelles ou modifiées.
- Les réglages sont dans `D:\SIE\moteur\configuration.env` et `D:\SIE\application\configuration.env` ; la clé dans
  `D:\SIE\secrets\openai.env` (lisible seulement par les administrateurs et le compte de service).
- En cas de souci : les journaux sont dans `D:\SIE\journaux`.
- À sauvegarder : `D:\SIE\application\donnees` (consultations, documents, base) et les fichiers de réglages.

## Limites connues

- Script relu mais jamais exécuté : à dérouler la première fois avec l'informaticien. `VERIFIER_SCRIPT.bat`
  vérifie seulement qu'il ne contient pas d'erreur d'écriture, sans rien installer.
- Le branchement de l'application sur notre rédaction reste à faire par le groupe 2 (voir
  `integration_groupe2/RACCORDEMENT.md`). En attendant, l'application rédige avec sa propre IA et la même clé.
- Droits sur les archives : avec les comptes Windows, chacun ne voit que les archives qu'il peut ouvrir sur le
  Synology. Avec des comptes créés dans l'outil, tout utilisateur de l'outil voit toutes les archives indexées
  (`SIE_RAG_DROITS=ouverts`). Avant d'ouvrir l'outil à tous, vérifier sur deux ou trois comptes que les droits
  relevés sur le Synology correspondent bien aux groupes Windows de SIE.
- L'index est dans un fichier local (SQLite). Si la recherche devient lente sur l'ensemble des archives,
  passer à PostgreSQL (réglage `SIE_RAG_BASE`).
