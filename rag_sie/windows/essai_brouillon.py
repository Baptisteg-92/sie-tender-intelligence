"""Essai réel : un brouillon de section rédigé à partir de passages triés par l'IA, puis relu face aux exigences.

Réglages lus dans l'environnement (SIE_RAG_*, SIE_LLM, SIE_RAG_RECLASSEUR=ia). Le résultat est écrit sur la sortie.
"""
from __future__ import annotations

import sys
from pathlib import Path

RACINE = Path(__file__).resolve().parents[2]
if str(RACINE) not in sys.path:
    sys.path.insert(0, str(RACINE))


def main(moteur=None) -> int:
    from rag_sie.controle import Constat, Controle, Point
    from rag_sie.entrepot import Filtre
    from rag_sie.moteur import Moteur
    from rag_sie.redaction import DemandeSection, rediger

    m = moteur or Moteur()
    d = DemandeSection(
        "Méthodologie de réalisation des travaux en site occupé",
        critere="Valeur technique : méthodologie de réalisation des études et travaux", ponderation=60,
        objet_marche="Modernisation du système de sécurité incendie d'une école maternelle, travaux en site occupé",
        exigences=["Organisation de chantier", "Méthode de travail",
                   "Travaux réalisés en site occupé, pendant le fonctionnement de l'école",
                   "Maintien de la sécurité incendie du bâtiment pendant le remplacement du système"],
        activites=["SSI"], controler=True)
    br = rediger(d, m.recherche, m.redacteur, Filtre(), m.journal, "essai")
    tri = m.reclasseur
    print(f"SECTION : {d.titre}\nMarché : {d.objet_marche}\nIA de rédaction : {br.moteur}  |  tri des passages : "
          f"{getattr(tri, 'nom', 'aucun')}{' (' + tri.bilan() + ')' if tri is not None and hasattr(tri, 'bilan') else ''}")
    if getattr(m, "avertissement_tri", ""):
        print("!", m.avertissement_tri)
    print(f"Statut : {br.statut}  |  coût total {br.cout_usd:.3f} $  |  [À COMPLÉTER] : {br.a_completer}\n")
    print("PASSAGES TROUVÉS (note de l'IA au tri : 3 = répond directement, 0 = hors sujet)")
    for p in br.passages:
        note = p.get("note_ia")
        print(f"  [{'envoyé' if p['envoye'] else 'non envoyé'}] note {note if note is not None else '-'}  {p['affaire'][:45]} / "
              f"{p['fichier'].split('/')[-1][:50]} p.{p['page']}" + (f"  ({p['motif']})" if p.get("motif") else ""))
    print("\nBROUILLON\n" + (br.texte or f"(pas de brouillon : {br.erreur})"))
    print("\nCITATIONS")
    for c in br.citations:
        print(f"  [{'ok' if c.verifiee else 'NON VÉRIFIÉE'}] {c.fichier.split('/')[-1][:50]} p.{c.page} : « {c.extrait[:120]} »")
    for a in br.avertissements:
        print("  !", a)
    if br.controle:
        ctl = Controle(**{**br.controle, "constats": [Constat(**{**c, "point": Point(**c["point"])}) for c in br.controle["constats"]]})
        print("\nRELECTURE DU BROUILLON FACE AU CRITÈRE ET AUX EXIGENCES\n" + ctl.texte())
    return 0


if __name__ == "__main__":
    sys.exit(main())
