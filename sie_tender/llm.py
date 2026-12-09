"""Adaptateur IA : le reste du code ne connaît que `ClientLLM`.

Quatre moteurs, choisis par variables d'environnement (ou dans l'interface) :

    SIE_LLM=aucun        (défaut) extraction par règles seulement
    SIE_LLM=ollama       modèle local, rien ne sort de la machine
    SIE_LLM=openai       API OpenAI (choix de SIE, 26/11/2026) : exige SIE_LLM_EXTERNE_AUTORISE=oui et
                         OPENAI_API_KEY ; SIE_OPENAI_URL=https://eu.api.openai.com/v1 si projet « Europe »
    SIE_LLM=anthropic    API Claude : exige SIE_LLM_EXTERNE_AUTORISE=oui et
                         ANTHROPIC_API_KEY ; usage par API validé par SIE
                         (novembre 2026), activé par l'administrateur du serveur.
    SIE_LLM_MODELE=...   modèle (défaut : gpt-6.2-sol pour OpenAI, claude-opus-5-5 pour Claude, mistral pour Ollama)
    SIE_LLM_EFFORT=...   low | medium | high (Claude, défaut medium)
    SIE_OLLAMA_URL=...   défaut http://localhost:11434
    ANTHROPIC_WORKSPACE_ID=wrkspc_...  si la clé n'est rattachée à aucun espace de travail

Chaque moteur sait faire trois choses :
- json()       : réponse JSON libre (complément de la fiche F1) ;
- texte()      : texte libre (brouillon de section du mémoire) ;
- texte_cite() : réponse appuyée sur des pages du DCE, avec les extraits cités.
Les extraits sont toujours revérifiés dans le texte des pièces par l'appelant.
"""
from __future__ import annotations

import json
import os
import re
import urllib.request
from dataclasses import dataclass, field
from typing import Any, Protocol

# Tarifs publics de l'API en dollars par million de jetons (entrée, sortie), pour l'estimation affichée.
TARIFS = {"gpt-6.2-sol": (2.0, 10.0), "gpt-6.2-astra": (8.0, 40.0), "gpt-6.1-terra": (1.0, 5.0),
          "claude-opus-5-5": (4.0, 20.0), "claude-sonnet-5-5": (2.0, 10.0), "claude-haiku-5-5": (0.10, 0.50)}


@dataclass
class PageDoc:
    """Une page de pièce transmise au modèle."""
    fichier: str
    page: int
    texte: str

    @property
    def titre(self) -> str:
        return f"{self.fichier} p.{self.page}"


@dataclass
class Citation:
    fichier: str
    page: int
    extrait: str


@dataclass
class Reponse:
    texte: str
    citations: list[Citation] = field(default_factory=list)
    cout_usd: float = 0.0
    erreur: str | None = None


class ClientLLM(Protocol):
    nom: str
    externe: bool

    def json(self, consigne: str, contenu: str, schema: dict | None = None, max_tokens: int = 4000) -> dict[str, Any] | None: ...

    def texte(self, consigne: str, contenu: str) -> Reponse: ...

    def texte_cite(self, consigne: str, question: str, pages: list[PageDoc]) -> Reponse: ...


class AucunLLM:
    nom = "aucun"
    externe = False
    contexte_max = 0
    dernier_cout, derniere_erreur = 0.0, None

    def json(self, consigne: str, contenu: str, schema: dict | None = None, max_tokens: int = 4000) -> dict[str, Any] | None:
        return None

    def texte(self, consigne: str, contenu: str) -> Reponse:
        return Reponse("", erreur="Aucune IA configurée.")

    def texte_cite(self, consigne: str, question: str, pages: list[PageDoc]) -> Reponse:
        return Reponse("", erreur="Aucune IA configurée.")


def _extraire_json(texte: str) -> dict[str, Any] | None:
    m = re.search(r"\{.*\}", texte.strip(), re.DOTALL)
    if not m:
        return None
    try:
        obj = json.loads(m.group(0))
    except json.JSONDecodeError:
        return None
    return obj if isinstance(obj, dict) else None


def _reparer_json(texte: str) -> dict[str, Any] | None:
    """Objet JSON coupé avant la fin (réponse trop longue) : on garde tout ce qui est complet. Le texte est coupé
    à la dernière virgule placée hors d'une chaîne, puis les crochets et accolades encore ouverts sont refermés."""
    debut = texte.find("{")
    if debut < 0:
        return None
    texte = texte[debut:]
    pile: list[str] = []
    coupes: list[tuple[int, str]] = []     # (position d'une virgule, fermetures à ajouter si l'on coupe là)
    dans_chaine = echappe = False
    for i, c in enumerate(texte):
        if dans_chaine:
            if echappe:
                echappe = False
            elif c == "\\":
                echappe = True
            elif c == '"':
                dans_chaine = False
        elif c == '"':
            dans_chaine = True
        elif c in "{[":
            pile.append("}" if c == "{" else "]")
        elif c in "}]":
            if pile:
                pile.pop()
        elif c == "," and pile:
            coupes.append((i, "".join(reversed(pile))))
    for position, fermetures in reversed(coupes[-50:]):
        try:
            obj = json.loads(texte[:position] + fermetures)
        except json.JSONDecodeError:
            continue
        return obj if isinstance(obj, dict) else None
    return None


CONSIGNE_CITATIONS_JSON = """
Les pages sont numérotées [n]. Réponds uniquement par un objet JSON :
{"reponse": "texte de la réponse", "citations": [{"page": n, "extrait": "citation exacte, 8 à 30 mots"}]}
Chaque citation est recopiée mot pour mot depuis la page [n]."""


class OllamaLLM:
    externe = False
    contexte_max = 24_000  # caractères envoyés : les modèles locaux ont un contexte réduit

    def __init__(self, modele: str | None = None, url: str | None = None):
        self.modele = modele or os.getenv("SIE_LLM_MODELE", "mistral")
        self.url = (url or os.getenv("SIE_OLLAMA_URL", "http://localhost:11434")).rstrip("/")
        self.nom = f"ollama:{self.modele}"

    @staticmethod
    def disponible(url: str | None = None) -> bool:
        url = (url or os.getenv("SIE_OLLAMA_URL", "http://localhost:11434")).rstrip("/")
        try:
            with urllib.request.urlopen(f"{url}/api/tags", timeout=0.5):
                return True
        except Exception:
            return False

    def _chat(self, consigne: str, contenu: str, format_json: bool) -> str | None:
        corps = {"model": self.modele, "stream": False, "options": {"temperature": 0},
                 "messages": [{"role": "system", "content": consigne}, {"role": "user", "content": contenu}]}
        if format_json:
            corps["format"] = "json"
        req = urllib.request.Request(f"{self.url}/api/chat", data=json.dumps(corps).encode(),
                                     headers={"Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=600) as r:
                return json.loads(r.read()).get("message", {}).get("content", "")
        except Exception:
            return None

    dernier_cout, derniere_erreur = 0.0, None

    def json(self, consigne: str, contenu: str, schema: dict | None = None, max_tokens: int = 4000) -> dict[str, Any] | None:
        if schema:
            consigne += "\nSchéma JSON attendu : " + json.dumps(schema, ensure_ascii=False)
        rep = self._chat(consigne, contenu, True)
        self.derniere_erreur = None if rep else f"Ollama ({self.url}) n'a pas répondu."
        return _extraire_json(rep) if rep else None

    def texte(self, consigne: str, contenu: str) -> Reponse:
        rep = self._chat(consigne, contenu, False)
        return Reponse(rep) if rep else Reponse("", erreur=f"Ollama ({self.url}) n'a pas répondu.")

    def texte_cite(self, consigne: str, question: str, pages: list[PageDoc]) -> Reponse:
        corps = "\n".join(f"\n[{i}] {p.titre}\n{p.texte}" for i, p in enumerate(pages, 1))
        rep = self._chat(consigne + CONSIGNE_CITATIONS_JSON, f"{corps}\n\nQuestion : {question}", True)
        obj = _extraire_json(rep or "")
        if not obj or not isinstance(obj.get("reponse"), str):
            return Reponse("", erreur="Réponse du modèle local inexploitable.")
        cites = []
        for c in obj.get("citations") or []:
            if isinstance(c, dict) and isinstance(c.get("page"), int) and 1 <= c["page"] <= len(pages):
                p = pages[c["page"] - 1]
                cites.append(Citation(p.fichier, p.page, str(c.get("extrait", ""))))
        return Reponse(obj["reponse"], cites)


class AnthropicLLM:
    externe = True
    contexte_max = 400_000  # caractères, environ 100 000 jetons
    lecture_max = 900_000   # relecture du dossier entier : environ 250 000 jetons, le modèle en accepte 1 million

    def __init__(self, modele: str | None = None, client: Any = None):
        if not externe_autorise():
            raise PermissionError(
                "API externe bloquée : définir SIE_LLM_EXTERNE_AUTORISE=oui uniquement "
                "avec l'accord écrit de SIE ou pour des documents fictifs ou publics."
            )
        if client is None:
            import anthropic

            # Clé non rattachée à un espace de travail : l'API exige l'identifiant de l'espace en en-tête.
            espace = os.getenv("ANTHROPIC_WORKSPACE_ID")
            client = anthropic.Anthropic(default_headers={"anthropic-workspace-id": espace} if espace else None)
        self.client = client
        self.modele = modele or os.getenv("SIE_LLM_MODELE", "claude-opus-5-5")
        self.effort = os.getenv("SIE_LLM_EFFORT", "medium")
        self.nom = f"claude:{self.modele}"
        self._fallback = "haiku" not in self.modele   # pas de relance côté serveur pour les modèles Haiku
        self._format = True                           # sortie JSON garantie par un schéma ; coupé si la plateforme le refuse
        self.dernier_cout, self.derniere_erreur = 0.0, None   # du dernier appel à json()

    def cout(self, usage: Any) -> float:
        entree, sortie = TARIFS.get(self.modele, (4.0, 20.0))
        u = lambda k: getattr(usage, k, 0) or 0  # noqa: E731
        jetons_entree = u("input_tokens") + 1.25 * u("cache_creation_input_tokens") + 0.1 * u("cache_read_input_tokens")
        return (jetons_entree * entree + u("output_tokens") * sortie) / 1_000_000

    def _appel(self, system: str, contenu: list[dict] | str, max_tokens: int = 16000, schema: dict | None = None) -> Any:
        sortie: dict = {"effort": self.effort}
        if schema:
            sortie["format"] = {"type": "json_schema", "schema": schema}
        args = dict(model=self.modele, max_tokens=max_tokens, system=system,
                    output_config=sortie, messages=[{"role": "user", "content": contenu}])
        if self._fallback and max_tokens <= 16000:
            # En cas de refus du modèle, l'API relance la requête sur un autre modèle.
            try:
                return self.client.beta.messages.create(betas=["server-side-fallback-2026-07-01"], fallbacks="default", **args)
            except Exception as e:  # compte ou SDK sans cette option : on continue sans
                if "fallback" not in str(e).lower():
                    raise
                self._fallback = False
        if max_tokens > 16000 and hasattr(self.client.messages, "stream"):
            # Longue réponse : en continu, sinon la bibliothèque refuse la demande (risque de coupure au bout de 10 min).
            try:
                with self.client.messages.stream(**args) as flux:
                    return flux.get_final_message()
            except Exception:
                # Envoi en continu impossible (bibliothèque ancienne, coupure réseau) : demande ordinaire, réponse
                # plus courte. Une vraie erreur (clé, crédit, schéma) se reproduira ci-dessous et sera signalée.
                args["max_tokens"] = 16000
        return self.client.messages.create(**args)

    def _executer(self, system: str, contenu: list[dict] | str, max_tokens: int = 16000,
                  schema: dict | None = None) -> tuple[Any, Reponse | None]:
        try:
            try:
                rep = self._appel(system, contenu, max_tokens, schema if self._format else None)
            except Exception as e:
                # Schéma refusé par la plateforme : même demande sans lui (la consigne impose déjà le JSON).
                if not (schema and self._format and any(m in str(e).lower() for m in ("format", "schema", "output_config"))):
                    raise
                self._format = False
                rep = self._appel(system, contenu, max_tokens)
        except Exception as e:
            nom = type(e).__name__
            msg = {"AuthenticationError": "clé API invalide ou absente (ANTHROPIC_API_KEY)",
                   "PermissionDeniedError": "la clé API n'a pas accès à ce modèle",
                   "RateLimitError": "trop de requêtes ou crédit API épuisé, réessayer plus tard",
                   "APIConnectionError": "connexion à l'API impossible",
                   "NotFoundError": f"modèle « {self.modele} » introuvable"}.get(nom, f"{nom} {str(e)[:300]}")
            if "workspace" in str(e).lower():
                msg = ("la clé API n'est rattachée à aucun espace de travail : ajouter le secret ANTHROPIC_WORKSPACE_ID "
                       "(identifiant wrkspc_… visible sur console.anthropic.com, Settings › Workspaces) "
                       "ou créer une clé depuis un espace de travail")
            return None, Reponse("", erreur=f"Appel à Claude impossible : {msg}.")
        if getattr(rep, "stop_reason", None) == "refusal":
            return rep, Reponse("", cout_usd=self.cout(rep.usage), erreur="Claude a refusé de répondre à cette demande.")
        return rep, None

    def json(self, consigne: str, contenu: str, schema: dict | None = None, max_tokens: int = 4000) -> dict[str, Any] | None:
        rep, err = self._executer(consigne + "\nRéponds uniquement par un objet JSON valide.", contenu, max_tokens, schema)
        self.dernier_cout = self.cout(rep.usage) if rep is not None else 0.0
        self.derniere_erreur = err.erreur if err else None
        if err or rep is None:
            return None
        texte = "".join(b.text for b in rep.content if getattr(b, "type", "") == "text")
        obj = _extraire_json(texte)
        self.reponse_coupee = False
        if obj is None and getattr(rep, "stop_reason", None) == "max_tokens":
            obj = _reparer_json(texte)       # réponse payée : on garde ce qui est complet plutôt que de tout perdre
            self.reponse_coupee = obj is not None
        if obj is None:
            coupe = " (réponse interrompue, trop longue)" if getattr(rep, "stop_reason", None) == "max_tokens" else ""
            self.derniere_erreur = f"réponse de Claude inexploitable{coupe}"
        return obj

    def texte(self, consigne: str, contenu: str) -> Reponse:
        rep, err = self._executer(consigne, contenu)
        if err:
            return err
        texte = "".join(b.text for b in rep.content if getattr(b, "type", "") == "text").strip()
        return Reponse(texte, cout_usd=self.cout(rep.usage))

    def texte_cite(self, consigne: str, question: str, pages: list[PageDoc]) -> Reponse:
        """Pages envoyées comme documents avec citations : l'API renvoie les passages exacts utilisés."""
        docs = [{"type": "document", "source": {"type": "text", "media_type": "text/plain", "data": p.texte},
                 "title": p.titre, "citations": {"enabled": True}} for p in pages if p.texte.strip()]
        if not docs:
            return Reponse("", erreur="Aucun texte lisible à transmettre.")
        docs[-1]["cache_control"] = {"type": "ephemeral"}  # questions suivantes sur le même DCE moins chères
        pages_lisibles = [p for p in pages if p.texte.strip()]
        rep, err = self._executer(consigne, docs + [{"type": "text", "text": question}])
        if err:
            return err
        morceaux, cites = [], []
        for b in rep.content:
            if getattr(b, "type", "") != "text":
                continue
            morceaux.append(b.text)
            for c in getattr(b, "citations", None) or []:
                i = getattr(c, "document_index", None)
                if isinstance(i, int) and 0 <= i < len(pages_lisibles):
                    p = pages_lisibles[i]
                    cites.append(Citation(p.fichier, p.page, getattr(c, "cited_text", "").strip()))
        return Reponse("".join(morceaux).strip(), cites, cout_usd=self.cout(rep.usage))


class OpenAILLM:
    """API OpenAI (Responses). Citations : sortie JSON imposée par un schéma, extraits revérifiés par l'appelant."""
    externe = True
    contexte_max = 400_000  # caractères

    SCHEMA_CITE = {"type": "object", "additionalProperties": False, "required": ["reponse", "citations"],
                   "properties": {"reponse": {"type": "string"}, "citations": {"type": "array", "items": {
                       "type": "object", "additionalProperties": False, "required": ["page", "extrait"],
                       "properties": {"page": {"type": "integer"}, "extrait": {"type": "string"}}}}}}

    def __init__(self, modele: str | None = None, client: Any = None):
        if not externe_autorise():
            raise PermissionError(
                "API externe bloquée : définir SIE_LLM_EXTERNE_AUTORISE=oui uniquement "
                "avec l'accord écrit de SIE ou pour des documents fictifs ou publics."
            )
        if client is None:
            from openai import OpenAI
            client = OpenAI(base_url=os.getenv("SIE_OPENAI_URL") or None, timeout=600, max_retries=2)
        self.client = client
        self.modele = modele or os.getenv("SIE_LLM_MODELE", "gpt-6.2-sol")
        self.effort = os.getenv("SIE_LLM_EFFORT", "medium")
        self.nom = f"openai:{self.modele}"
        self.dernier_cout, self.derniere_erreur = 0.0, None   # du dernier appel à json()

    def cout(self, usage: Any) -> float:
        if usage is None:
            return 0.0
        e, s = TARIFS.get(self.modele, (2.0, 10.0))
        d = getattr(usage, "input_tokens_details", None)
        cache = (getattr(d, "cached_tokens", 0) or 0) if d else 0
        entree = (getattr(usage, "input_tokens", 0) or 0) - cache + 0.1 * cache
        return (entree * e + (getattr(usage, "output_tokens", 0) or 0) * s) / 1_000_000

    def _appel(self, consigne: str, contenu: str, schema: dict | None, max_tokens: int = 16000) -> tuple[Any, Reponse | None]:
        args = dict(model=self.modele, instructions=consigne, input=contenu, reasoning={"effort": self.effort},
                    max_output_tokens=max_tokens, store=False)
        if schema:
            args["text"] = {"format": {"type": "json_schema", "name": "reponse", "schema": schema, "strict": True}}
        try:
            rep = self.client.responses.create(**args)
        except Exception as e:
            nom = type(e).__name__
            msg = {"AuthenticationError": "clé API invalide ou absente (OPENAI_API_KEY)",
                   "PermissionDeniedError": "la clé API n'a pas accès à ce modèle",
                   "RateLimitError": "trop de requêtes ou crédit API épuisé, réessayer plus tard",
                   "APIConnectionError": "connexion à l'API impossible",
                   "NotFoundError": f"modèle « {self.modele} » introuvable"}.get(nom, f"{nom} {str(e)[:300]}")
            return None, Reponse("", erreur=f"Appel à OpenAI impossible : {msg}.")
        for item in getattr(rep, "output", None) or []:
            for c in getattr(item, "content", None) or []:
                if getattr(c, "type", "") == "refusal":
                    return rep, Reponse("", cout_usd=self.cout(rep.usage), erreur="OpenAI a refusé de répondre à cette demande.")
        return rep, None

    def json(self, consigne: str, contenu: str, schema: dict | None = None, max_tokens: int = 4000) -> dict[str, Any] | None:
        rep, err = self._appel(consigne + "\nRéponds uniquement par un objet JSON valide.", contenu, schema, max_tokens)
        self.dernier_cout = self.cout(getattr(rep, "usage", None)) if rep is not None else 0.0
        self.derniere_erreur = err.erreur if err else None
        if err or rep is None:
            return None
        obj = _extraire_json(getattr(rep, "output_text", "") or "")
        if obj is None:
            coupe = " (réponse interrompue, trop longue)" if getattr(rep, "status", "") == "incomplete" else ""
            self.derniere_erreur = f"réponse d'OpenAI inexploitable{coupe}"
        return obj

    def texte(self, consigne: str, contenu: str) -> Reponse:
        rep, err = self._appel(consigne, contenu, None)
        if err:
            return err
        texte = (getattr(rep, "output_text", "") or "").strip()
        if getattr(rep, "status", "") == "incomplete":
            texte += "\n\n[À COMPLÉTER : réponse interrompue, trop longue]"
        return Reponse(texte, cout_usd=self.cout(rep.usage))

    def texte_cite(self, consigne: str, question: str, pages: list[PageDoc]) -> Reponse:
        lisibles = [p for p in pages if p.texte.strip()]
        if not lisibles:
            return Reponse("", erreur="Aucun texte lisible à transmettre.")
        corps = "\n".join(f"\n[{i}] {p.titre}\n{p.texte}" for i, p in enumerate(lisibles, 1))
        # Pages d'abord, question ensuite : OpenAI met en cache le début identique des requêtes sur un même DCE.
        rep, err = self._appel(consigne + CONSIGNE_CITATIONS_JSON, f"{corps}\n\nQuestion : {question}", self.SCHEMA_CITE)
        if err:
            return err
        try:
            obj = json.loads(getattr(rep, "output_text", "") or "")
        except ValueError:
            obj = None
        if not isinstance(obj, dict) or not isinstance(obj.get("reponse"), str):
            return Reponse("", cout_usd=self.cout(rep.usage), erreur="Réponse d'OpenAI inexploitable.")
        cites = [Citation(lisibles[c["page"] - 1].fichier, lisibles[c["page"] - 1].page, str(c.get("extrait", "")))
                 for c in obj.get("citations") or []
                 if isinstance(c, dict) and isinstance(c.get("page"), int) and 1 <= c["page"] <= len(lisibles)]
        return Reponse(obj["reponse"], cites, cout_usd=self.cout(rep.usage))


def externe_autorise() -> bool:
    return os.getenv("SIE_LLM_EXTERNE_AUTORISE", "").lower() in ("oui", "1", "true")


def moteurs_disponibles() -> list[str]:
    """Moteurs utilisables ici : « aucun » toujours, OpenAI / Claude si autorisés et clé présente, Ollama s'il répond."""
    out = ["aucun"]
    if externe_autorise() and os.getenv("OPENAI_API_KEY"):
        out.append("openai")
    if externe_autorise() and (os.getenv("ANTHROPIC_API_KEY") or os.getenv("ANTHROPIC_AUTH_TOKEN")):
        out.append("anthropic")
    if OllamaLLM.disponible():
        out.append("ollama")
    return out


def client(choix: str | None = None) -> ClientLLM:
    choix = (choix or os.getenv("SIE_LLM", "aucun")).lower()
    if choix == "ollama":
        return OllamaLLM()
    if choix in ("openai", "gpt"):
        return OpenAILLM()
    if choix in ("anthropic", "claude"):
        return AnthropicLLM()
    return AucunLLM()


def client_depuis_env() -> ClientLLM:
    return client()
