"""Assemblage des briques à partir de la configuration : un seul objet pour la ligne de commande et le service."""
from __future__ import annotations

from functools import cached_property
from pathlib import Path

from .config import ConfigRAG
from .droits import lecteur_droits
from .encodeurs import encodeur as choisir_encodeur
from .encodeurs import reclasseur as choisir_reclasseur
from .entrepot import ouvrir
from .indexation import EtatSynchro, Indexeur
from .recherche import Recherche
from .redacteurs import Redacteur
from .redacteurs import redacteur as choisir_redacteur
from .redaction import Journal

VERSION = "0.1.0"


class Moteur:
    def __init__(self, config: ConfigRAG | None = None, encodeur=None, redacteur: Redacteur | None = None):
        self.config = config or ConfigRAG.depuis_env()
        self.config.donnees.mkdir(parents=True, exist_ok=True)
        self._encodeur, self._redacteur = encodeur, redacteur

    @cached_property
    def encodeur(self):
        return self._encodeur or choisir_encodeur(self.config.encodeur)

    @cached_property
    def entrepot(self):
        return ouvrir(self.config.base, self.encodeur.nom, self.encodeur.dimension)

    @cached_property
    def reclasseur(self):
        """« auto » (défaut) ou « ia » : tri des passages par l'IA (voir tri.py). Essai du 09/12/2026 sur 10 affaires
        réelles : bon passage dans les 5 premiers pour 20 questions sur 20 avec le tri (modèle rapide), 18 sans,
        pour 0,0015 $ et 2 s par recherche. Si l'IA n'est pas utilisable (pas d'autorisation,
        pas de clé, bibliothèque absente), la recherche fonctionne sans tri et le dit dans `avertissement_tri`."""
        self.avertissement_tri = ""
        choix = self.config.reclasseur.lower()
        if choix not in ("ia", "auto"):
            return choisir_reclasseur(self.config.reclasseur)
        from .redacteurs import redacteur_tri
        from .tri import ReclasseurIA
        auto = choix == "auto"   # réglage par défaut : tri par l'IA dès qu'une IA externe est autorisée et configurée
        try:
            red = redacteur_tri()
        except Exception as e:
            if not auto:
                self.avertissement_tri = f"Tri des passages par l'IA indisponible : {type(e).__name__} {str(e)[:200]}"
            return None
        if red.nom == "aucun" or (auto and not getattr(red, "externe", False)):
            if not auto:
                self.avertissement_tri = "Tri des passages par l'IA demandé, mais aucune IA n'est configurée (SIE_LLM)."
            return None
        return ReclasseurIA(red, self.journal)

    @cached_property
    def recherche(self) -> Recherche:
        return Recherche(self.entrepot, self.encodeur, self.reclasseur)

    @cached_property
    def indexeur(self) -> Indexeur:
        return Indexeur(self.entrepot, self.encodeur, lecteur_droits(self.config.droits, Path(self.config.archives or ".")),
                        self.config)

    @cached_property
    def redacteur(self) -> Redacteur:
        """Créé à la première demande : une IA extérieure non autorisée lève une erreur explicite à ce moment-là."""
        return self._redacteur or choisir_redacteur()

    @cached_property
    def journal(self) -> Journal:
        return Journal(self.config.donnees)

    @property
    def etat_synchro(self) -> EtatSynchro:
        return EtatSynchro(self.config.donnees)

    def fermer(self) -> None:
        if "entrepot" in self.__dict__:
            self.entrepot.fermer()
