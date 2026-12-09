# Raccordement avec l'application du groupe 2 (SIE-Tender-AI)

État au 09/12/2026, dépôt du groupe 2 lu au commit `5cea33c` (05/12). Rien n'est encore branché chez eux.

## Ce qu'on a constaté

L'application du groupe 2 est déjà une application complète : serveur FastAPI (`server.py`, environ 100 routes),
base SQLite ou PostgreSQL, connexion par l'annuaire Windows de SIE, Docker. Elle couvre tout le parcours
d'une consultation : import du dossier de consultation, analyse, fiche de renseignement, métrés, demandes de prix,
DPGF, chiffrage, planning, mémoire technique, contrôle final et archive ZIP.

Elle a aussi sa propre IA (OpenAI, clé dans `~/SIE_data/ia.env`) :
- `redaction_ia.py` rédige une section du mémoire avec sources citées `[S1]` et contrôle des chiffres ;
- `analyse_ia.py` fait trois lectures ciblées du dossier (fiche du lot, règles du mémoire, questions-réponses).

Son point faible est la partie archives : elle ne cherche que dans les anciens mémoires **importés un par un** dans
l'application (catégorie « Mémoire technique »), par simple recherche de mots (BM25), sans OCR. L'écran
« Bibliothèque historique, RAG local » est une maquette non connectée.

Notre moteur `rag_sie` fait précisément ce qui leur manque : lecture directe des archives SIE 2022-2026 sur le
partage, OCR des scans, recherche par mots et par sens (bge-m3), respect des droits Windows, synchronisation
automatique, tri des passages et contrôle du mémoire complet par l'IA.

## Ce qu'on propose

**Leur application devient l'outil final. Notre moteur d'archives devient un service interne qu'elle appelle.**
Notre application Streamlit reste une démo et un banc d'essai ; on ne la fusionne pas avec la leur.

| Étape | Qui la garde | Pourquoi |
|---|---|---|
| Interface, comptes, consultations, analyse du dossier, fiche, chiffrage, DPGF, planning, contrôle final | Groupe 2 | Déjà fait et intégré chez eux |
| Rédaction d'une section du mémoire (appel OpenAI, contrôle des sources) | Groupe 2 (`redaction_ia.py`) | Déjà branchée sur leur écran Mémoire |
| Recherche dans les archives SIE (passages d'anciens mémoires) | Groupe 1 (`rag_sie`) | OCR, sens, droits, volume réel |
| Synchronisation des archives | Groupe 1 (`rag_sie`) | Le bouton de leur écran appelle notre service |
| Contrôle du mémoire complet face aux critères | Groupe 1 (`rag_sie /control`) | En option, deuxième temps |

Une seule IA de rédaction (la leur) évite deux réglages OpenAI et deux façons d'écrire. L'idée d'un `POST /api/ask`
de notre côté n'a plus lieu d'être : leur serveur est déjà le « backend ».

## Contrat d'API

Le **serveur** du groupe 2 appelle notre service (jamais le navigateur), sur le réseau interne :

```
SIE_RAG_URL=http://127.0.0.1:8600      SIE_RAG_JETON=<secret partagé>
Authorization: Bearer <SIE_RAG_JETON>
X-SIE-Utilisateur: <identifiant Windows de l'utilisateur connecté>
X-SIE-Groupes: <groupes de l'annuaire, séparés par ;>
```

| Route | Sert à | Réponse utile |
|---|---|---|
| `POST /search` `{requete, k, activites?, type_ouvrage?, contexte?}` | Passages d'archives | `resultats[]` : texte, fichier, page, affaire, année, titres, score, chemin_partage |
| `GET /health` | État de l'index | documents, dernière synchro, avertissements |
| `POST /sync` puis `GET /sync/status` | Relire les archives | 202, 403 si l'utilisateur n'est pas admin, 409 si déjà en cours |
| `POST /control` `{memoire, points[]}` | Contrôle du mémoire (option) | points couverts, partiels, absents |

Le fichier [`client_rag.py`](client_rag.py) fait tout cela en un seul fichier (dépendance : httpx). Il rend les
passages **au format des extraits de `redaction_ia.py`** (`texte`, `source`, `page`, `origine='archive'`, `score`),
donc ils s'ajoutent sans transformation. Testé contre notre service : `tests/test_integration_groupe2.py`.

## Ce que le groupe 2 aurait à changer (quand on branchera)

Environ 30 lignes, rien n'est appliqué chez eux pour l'instant :

1. Copier `client_rag.py` à la racine de leur dépôt.
2. `server.py`, route `/api/ia/{consultation}/rediger` : si `ClientRAG.depuis_environnement()` existe, prendre les
   passages d'archives chez nous au lieu de la catégorie « memoire » :
   ```python
   rag = client_rag.ClientRAG.depuis_environnement()
   if rag:
       u = UTILISATEUR.get()
       try:
           arch = rag.chercher(f"{critere['libelle']} {consignes}", u['identifiant'], u.get('groupes'), k=6)
       except client_rag.ErreurRAG:
           arch = None          # repli : recherche locale actuelle
   ```
   puis, dans `redaction_ia.rediger`, utiliser `arch` à la place des extraits `origine == 'archive'` de l'index BM25
   (petit paramètre `archives_externes=None` à ajouter).
3. `GET /api/history/search` : renvoyer `rag.recherche_historique(q, ...)` quand le service est configuré.
4. Bouton « Lancer une synchronisation » (`static/app.js`, `sieRagSyncNow`) : appeler une nouvelle route de leur
   serveur, par exemple `POST /api/rag/sync` → `rag.synchroniser(...)`, au lieu d'appeler le service depuis le
   navigateur (le jeton ne doit pas arriver dans le navigateur, et l'appel direct serait bloqué par le navigateur).
5. Garder les groupes de l'annuaire (`memberOf`) dans la session à la connexion : `authentification.py` les lit déjà
   pour en déduire le rôle, mais ne les conserve pas. Sans eux, notre service ne voit que les archives ouvertes à tous.

## Installation sur le serveur SIE

Deux programmes sur le même serveur : leur application (port 8000, ouverte aux postes SIE) et notre service
(port 8600, fermé à l'extérieur, seule leur application l'appelle). Les deux peuvent partager le même PostgreSQL
avec deux bases séparées.

## Points à régler ensemble

- **Windows ou Docker** : le serveur SIE est sous Windows Server 2025 ; leur installation serveur est en Docker
  Linux. Notre service tourne directement sous Windows (`python -m rag_sie servir`). À décider avec SIE.
- **Une seule clé OpenAI** (compte SIE) pour les deux, réglée chez eux ; chez nous seulement si le contrôle du
  mémoire par l'IA est retenu.
- **Groupes admin** autorisés à lancer une synchronisation (`SIE_RAG_GROUPES_ADMIN`) : par exemple le groupe
  Windows qui donne le rôle « admin » dans leur application.
- **Doublons à ne pas maintenir deux fois** : notre analyse du dossier, notre fiche et notre chiffrage restent dans
  la démo Streamlit, sans nouveau développement.
