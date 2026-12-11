"""Client du moteur d'archives SIE (rag_sie), à copier tel quel dans l'application du groupe 2 (SIE-Tender-AI).

Un seul fichier, seule dépendance : httpx (déjà utilisée par redaction_ia.py). Il est appelé par le serveur
de l'application (server.py), jamais par le navigateur : le jeton du service ne sort pas du serveur.

Configuration (même fichier que la clé de l'IA, ~/SIE_data/ia.env, ou variables d'environnement) :
    SIE_RAG_URL=http://127.0.0.1:8600     adresse interne du service (python -m rag_sie servir)
    SIE_RAG_JETON=...                     secret partagé, identique des deux côtés
Sans SIE_RAG_URL, depuis_environnement() renvoie None et l'application garde sa recherche locale BM25.

Les passages sont rendus au format des extraits de redaction_ia.py :
    {'texte', 'source', 'page', 'origine': 'archive', 'score'} + 'affaire', 'annee', 'titres', 'chemin_partage'
On peut donc les ajouter tels quels à la liste « archives » de redaction_ia.rediger().

Droits : le service filtre les passages selon les droits Windows des fichiers d'archives. Il faut donc lui
transmettre l'identifiant Windows de l'utilisateur connecté et ses groupes de l'annuaire (memberOf).
"""
from __future__ import annotations

import os
import re
from urllib.parse import quote

import httpx

DELAI = 30.0
# Brouillon d'une section (recherches, tri, rédaction, relecture) : souvent 1 à 3 min avec un modèle qui raisonne ;
# contrôle d'un mémoire entier : parfois plus. Avec 30 s, l'application afficherait « moteur injoignable » alors que le travail se fait.
DELAI_IA = 600.0


def _nombre(v) -> float | None:
    """Pondération telle que l'application la stocke (40, « 40 », « 40 % », « 40,5 pts ») -> 40.0 ; sinon None."""
    if isinstance(v, (int, float)) and not isinstance(v, bool):
        return float(v)
    m = re.search(r'\d+(?:[.,]\d+)?', str(v or ''))
    return float(m.group(0).replace(',', '.')) if m else None


class ErreurRAG(RuntimeError):
    """Service injoignable ou réponse refusée ; le message est lisible par l'utilisateur."""


class ClientRAG:
    def __init__(self, url: str, jeton: str = '', delai: float = DELAI, client: httpx.Client | None = None):
        self.url = url.rstrip('/')
        self.jeton = jeton
        self._client = client or httpx.Client(base_url=self.url, timeout=delai)

    @classmethod
    def depuis_environnement(cls) -> 'ClientRAG | None':
        url = os.environ.get('SIE_RAG_URL', '').strip()
        return cls(url, os.environ.get('SIE_RAG_JETON', '').strip()) if url else None

    # ------------------------------------------------------------------ appels bas niveau
    def _entetes(self, identifiant: str, groupes: list[str] | None) -> dict:
        # En-têtes HTTP en ASCII seulement : un nom accentué (« Bureau d'études ») est encodé en %XX, le service le décode.
        e = {'X-SIE-Utilisateur': quote(identifiant or 'inconnu', safe='\\@.-_ '),
             'X-SIE-Groupes': ';'.join(quote(g, safe='\\@.-_ =,') for g in groupes or [])}
        if self.jeton:
            e['Authorization'] = f'Bearer {self.jeton}'
        return e

    def _appel(self, methode: str, chemin: str, identifiant: str, groupes, json=None, delai: float | None = None) -> dict:
        try:
            r = self._client.request(methode, chemin, headers=self._entetes(identifiant, groupes), json=json,
                                     **({'timeout': delai} if delai else {}))
        except httpx.TimeoutException as exc:
            raise ErreurRAG("Le moteur d'archives n'a pas répondu à temps : réessayer, ou réduire la demande.") from exc
        except httpx.HTTPError as exc:
            raise ErreurRAG(f"Moteur d'archives injoignable ({exc.__class__.__name__}).") from exc
        if r.status_code >= 400:
            try:
                detail = r.json().get('detail', '')
            except ValueError:
                detail = r.text[:200]
            raise ErreurRAG(f"Moteur d'archives : erreur {r.status_code} {detail}".strip())
        return r.json()

    # ------------------------------------------------------------------ usages de l'application
    def chercher(self, requete: str, identifiant: str, groupes: list[str] | None = None, k: int = 6,
                 activites: list[str] | None = None, type_ouvrage: str | None = None, contexte: str = '',
                 annee_min: int | None = None) -> list[dict]:
        """Passages d'anciens mémoires SIE, au format des extraits de redaction_ia.py."""
        corps = {'requete': requete[:2000], 'k': k, 'contexte': contexte[:2000]}
        if activites:
            corps['activites'] = activites
        if type_ouvrage:
            corps['type_ouvrage'] = type_ouvrage
        if annee_min:
            corps['annee_min'] = annee_min
        res = self._appel('POST', '/search', identifiant, groupes, corps)['resultats']
        return [{'texte': p['texte'], 'source': p['fichier'], 'page': p.get('page'), 'origine': 'archive',
                 'score': round(float(p.get('score') or 0), 4), 'affaire': p.get('affaire'), 'annee': p.get('annee'),
                 'titres': p.get('chemin_titres') or '', 'chemin_partage': p.get('chemin_partage') or p['fichier'],
                 'document_id': p.get('document_id')} for p in res]

    def recherche_historique(self, q: str, identifiant: str, groupes: list[str] | None = None, k: int = 20) -> dict:
        """Même réponse que GET /api/history/search de server.py, pour l'onglet « Recherche dans les mémoires »."""
        out = [{'filename': p['source'].rsplit('/', 1)[-1], 'consultation': p['affaire'] or '', 'page': p['page'],
                'excerpt': p['texte'][:480], 'score': p['score'], 'document_id': p['document_id'],
                'chemin_partage': p['chemin_partage'], 'titres': p['titres']}
               for p in self.chercher(q, identifiant, groupes, k=k)]
        return {'results': out, 'notice': "Passages d'anciens mémoires SIE (archives 2022-2026) : "
                                          "à adapter et vérifier avant réutilisation."}

    def statut(self, identifiant: str = '', groupes: list[str] | None = None) -> dict:
        """État du moteur : index, dernière synchronisation, avertissements. Ne lève pas d'erreur."""
        try:
            return {'joignable': True, **self._appel('GET', '/health', identifiant, groupes)}
        except ErreurRAG as exc:
            return {'joignable': False, 'message': str(exc)}

    def synchroniser(self, identifiant: str, groupes: list[str] | None = None, forcer: bool = False) -> dict:
        """Relit les archives (fichiers ajoutés ou modifiés). Réservé aux groupes admin du service (403 sinon)."""
        r = self._appel('POST', '/sync', identifiant, groupes, {'forcer': forcer})
        return {**r, 'message': 'Synchronisation lancée : les nouvelles archives seront consultables à la fin.'}

    def suivi_synchro(self, identifiant: str, groupes: list[str] | None = None) -> dict:
        return self._appel('GET', '/sync/status', identifiant, groupes)

    def rediger_section(self, titre: str, identifiant: str, groupes: list[str] | None = None, consigne: str = '',
                        critere: str | None = None, ponderation: float | None = None, exigences: list[str] | None = None,
                        objet_marche: str = '', lot: str | None = None, activites: list[str] | None = None,
                        controler: bool = True) -> dict:
        """Option B : brouillon de section rédigé par notre moteur (recherche par exigence, chapitres d'origine,
        citations vérifiées). Réponse : texte, statut (propose | passages_seuls | erreur), passages, citations,
        a_completer, avertissements, controle. Sans IA configurée côté service : statut « passages_seuls »."""
        corps = {'titre': titre[:300], 'consigne': (consigne or '')[:4000], 'critere': (critere or '')[:1000] or None,
                 'ponderation': _nombre(ponderation), 'exigences': [str(e)[:2000] for e in exigences or []][:40],
                 'objet_marche': (objet_marche or '')[:4000], 'lot': (lot or '')[:300] or None, 'activites': (activites or [])[:20],
                 'controler': controler}
        return self._appel('POST', '/draft', identifiant, groupes, corps, delai=DELAI_IA)

    def controler_memoire(self, memoire: str, points: list[dict], identifiant: str, groupes: list[str] | None = None,
                          objet_marche: str = '') -> dict:
        """Contrôle d'un mémoire complet face aux critères (points : {'texte', 'nature', 'poids', 'ref'})."""
        points = [{**p, 'poids': _nombre(p.get('poids'))} for p in points]
        return self._appel('POST', '/control', identifiant, groupes,
                           {'memoire': memoire, 'points': points, 'objet_marche': objet_marche}, delai=DELAI_IA)
