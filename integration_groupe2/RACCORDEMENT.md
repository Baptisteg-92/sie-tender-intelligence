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

| Étape | Qui la garde |
|---|---|
| Interface, comptes, consultations, analyse du dossier, fiche, chiffrage, DPGF, planning, contrôle final | Groupe 2 |
| Recherche dans les archives SIE et synchronisation des archives | Groupe 1 (`rag_sie`) |
| Rédaction d'une section du mémoire | Groupe 1 (`rag_sie /draft`), avec OpenAI : option B retenue |
| Contrôle du mémoire complet face aux critères | Groupe 1 (`rag_sie /control`), en option |

L'idée d'un `POST /api/ask` de notre côté n'a plus lieu d'être : leur serveur est déjà le « backend ».

### Qui rédige le mémoire : deux options

**Option A, leur rédaction nourrie par nos passages.** Leur `redaction_ia.py` garde la main ; on lui fournit
seulement les passages d'archives (`/search`).
- Pour : changement minimal chez eux, leur écran et leurs contrôles restent tels quels.
- Contre : on perd ce que notre rédaction fait en plus : une recherche par élément demandé par l'acheteur,
  les chapitres d'origine complets envoyés à l'IA, les sous-thèmes proposés par l'IA quand l'acheteur ne détaille
  rien, les citations vérifiées dans le texte des passages.

**Option B, notre rédaction appelée par leur écran.** Leur bouton « Rédiger » appelle notre `/draft` ; ils
affichent le texte, les sources et les alertes que nous renvoyons.
- Pour : meilleure qualité mesurée. Sur un appel d'offres passé rejoué à l'aveugle (ENS), notre brouillon reprend
  31 des 45 idées du vrai mémoire, contre 16 sur 47 avec la version précédente.
- Contre : un peu plus de travail chez eux (adapter l'affichage à notre réponse), et la clé OpenAI se règle
  chez nous.

**Décision de Baptiste (09/12) : option B, avec OpenAI comme IA.** Notre service se règle avec
`SIE_LLM=openai`, `OPENAI_API_KEY` et, au choix, `SIE_OPENAI_URL=https://eu.api.openai.com/v1`.
La clé est **celle du compte OpenAI de SIE, la même que leur application** (`~/SIE_data/ia.env`), saisie une seule
fois sur le serveur et lue par les deux programmes. Les clés temporaires des essais (Anthropic, OpenAI de Baptiste)
ne sont pas utilisées.
Leur rédaction reste en repli automatique si notre service ne répond pas. Leur lecture IA du dossier
(`analyse_ia.py`) reste chez eux.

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
| `POST /draft` `{titre, critere?, ponderation?, exigences[], objet_marche?, lot?, consigne?}` | Option B : brouillon de section | texte, statut, passages, citations vérifiées, à compléter, avertissements, contrôle |
| `POST /control` `{memoire, points[]}` | Contrôle du mémoire (option) | points couverts, partiels, absents |

Le fichier [`client_rag.py`](client_rag.py) fait tout cela en un seul fichier (dépendance : httpx). Il rend les
passages **au format des extraits de `redaction_ia.py`** (`texte`, `source`, `page`, `origine='archive'`, `score`),
donc ils s'ajoutent sans transformation. Testé contre notre service : `tests/test_integration_groupe2.py`.

## Ce que le groupe 2 aurait à changer (quand on branchera)

Environ 30 lignes, rien n'est appliqué chez eux pour l'instant :

1. Copier `client_rag.py` à la racine de leur dépôt.
2. `server.py`, route `/api/ia/{consultation}/rediger`.
   **Option B (retenue)** : appeler `rag.rediger_section(titre=critere['libelle'], critere=<intitulé du critère de
   notation, pas son code>, ponderation=critere.get('poids'), exigences=<ce que l'acheteur demande pour ce chapitre
   seulement, pas toutes les vigilances du dossier>, lot=lot, consigne=consignes, ...)` et renvoyer sa réponse à
   l'écran Mémoire ; en cas d'`ErreurRAG`, garder leur rédaction actuelle.
   **Attention** : un brouillon prend 1 à 3 minutes. La route qui appelle `rediger_section` ou `controler_memoire`
   doit être déclarée avec `def` (FastAPI la fait alors tourner à part), pas avec `async def` : sinon toute
   l'application reste figée pour tous les utilisateurs pendant la rédaction. Afficher un message d'attente à l'écran.
   Pour mémoire, **option A** (non retenue) : si `ClientRAG.depuis_environnement()` existe, prendre les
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
- **Clé OpenAI** : une seule, celle du compte SIE (avec son plafond mensuel), partagée par leur lecture IA du
  dossier, leur repli et notre rédaction. Le futur script d'installation la demande une fois et l'écrit dans un
  fichier lu par les deux programmes, hors dépôt.
- **Groupes admin** autorisés à lancer une synchronisation (`SIE_RAG_GROUPES_ADMIN`) : par exemple le groupe
  Windows qui donne le rôle « admin » dans leur application.
- **Doublons à ne pas maintenir deux fois** : notre analyse du dossier, notre fiche et notre chiffrage restent dans
  la démo Streamlit, sans nouveau développement.
