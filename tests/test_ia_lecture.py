"""L'IA en second lecteur du dossier : rapprochement de sa lecture avec celle des règles."""
from sie_tender.f6_archives import ChapitreCadre
from sie_tender.ia_lecture import SCHEMA, pages_a_lire, relire_analyse
from sie_tender.llm import AucunLLM
from sie_tender.models import (Champ, Consultation, Critere, Exigence, CategorieExigence, Lot, Page, Piece, PieceAFournir, Source,
                               Statut, TypePiece)

P1 = ("Lettre de consultation\nObjet : amélioration des conditions de désenfumage du parking, 12 rue des Lilas à Maisons-Alfort.\n"
      "Les offres devront être remises au plus tard le 24 février 2025 à 12h00 sur la plateforme.\n"
      "Une visite du site est obligatoire ; l'attestation de visite signée est jointe à l'offre.\n"
      "Le marché n'est pas alloti.")
P2 = ("Jugement des offres\n- CRITERE 1 : Valeur technique, notée sur\n60 points\n  Sous-critère 1 : moyens humains affectés au chantier, 20 points\n"
      "    EA1 : composition de l'équipe d'encadrement\n  Sous-critère 2 : méthodologie en site occupé, 40 points\n- CRITERE 2 : Prix des prestations, 40 points\n"
      "Pièces de l'offre : l'acte d'engagement, le mémoire technique, le planning prévisionnel détaillé et l'attestation de visite.\n"
      "L'offre d'un candidat qui n'a pas effectué la visite sera éliminée.\n"
      "Les pénalités de retard sont de 500 euros par jour calendaire.")
RC = Piece(fichier="Lettre consultation.pdf", type=TypePiece.RC, nb_pages=2, pages=[Page(numero=1, texte=P1), Page(numero=2, texte=P2)])
DPGF = Piece(fichier="DPGF.xlsx", type=TypePiece.DPGF, nb_pages=1, pages=[Page(numero=1, texte="Poste 1 : 12 000 euros")])
SRC = Source(piece_id=RC.id, fichier=RC.fichier, page=1, extrait="x")


class FauxLLM:
    nom, externe, contexte_max = "faux", True, 100_000
    dernier_cout, derniere_erreur = 0.42, None

    def __init__(self, rep):
        self.rep, self.recu, self.schema = rep, None, None

    def json(self, consigne, contenu, schema=None, max_tokens=4000):
        self.recu, self.schema, self.consigne = contenu, schema, consigne
        return self.rep


def lecture(**surcharges):
    rep = {
        "champs": [
            {"nom": "objet", "valeur": "Amélioration des conditions de désenfumage du parking, 12 rue des Lilas à Maisons-Alfort", "page": 1,
             "extrait": "amélioration des conditions de désenfumage du parking, 12 rue des Lilas"},
            {"nom": "date_limite_remise", "valeur": "24 février 2025 à 12h00", "page": 2,          # mauvaise page : retrouvée quand même
             "extrait": "remises au plus tard le 24 février 2025 à 12h00 sur la plateforme"},
            {"nom": "visite_obligatoire", "valeur": "Oui", "page": 1, "extrait": "Une visite du site est obligatoire"},
            {"nom": "maitre_ouvrage", "valeur": "Immobilière 3F", "page": 1, "extrait": "le maître d'ouvrage est Immobilière 3F, société anonyme"},
            {"nom": "procedure", "valeur": "", "page": 1, "extrait": ""},
        ],
        "lots": [{"numero": "1", "intitule": "Lot unique", "page": 1, "extrait": "Le marché n'est pas alloti."}],
        "criteres": [
            {"intitule": "Valeur technique", "ponderation": "60", "niveau": 1, "page": 2, "extrait": "CRITERE 1 : Valeur technique, notée sur 60 points"},
            {"intitule": "Moyens humains affectés au chantier", "ponderation": "20 points", "niveau": 2, "page": 2,
             "extrait": "Sous-critère 1 : moyens humains affectés au chantier, 20 points"},
            {"intitule": "Composition de l'équipe d'encadrement", "ponderation": "", "niveau": 3, "page": 2,
             "extrait": "EA1 : composition de l'équipe d'encadrement"},
            {"intitule": "Méthodologie en site occupé", "ponderation": "40", "niveau": 2, "page": 2,
             "extrait": "Sous-critère 2 : méthodologie en site occupé, 40 points"},
            {"intitule": "Prix des prestations", "ponderation": "40", "niveau": 1, "page": 2, "extrait": "CRITERE 2 : Prix des prestations, 40 points"},
        ],
        "pieces_a_remettre": [
            {"intitule": "Mémoire technique", "etape": "offre", "page": 2, "extrait": "l'acte d'engagement, le mémoire technique, le planning"},
            {"intitule": "Planning prévisionnel détaillé", "etape": "offre", "page": 2, "extrait": "le planning prévisionnel détaillé et l'attestation de visite"},
            {"intitule": "Note de calcul", "etape": "offre", "page": 2, "extrait": "une note de calcul des sections de câbles est exigée"},
        ],
        "cadre_memoire": {"impose": False, "page": 0, "chapitres": []},
        "vigilances": [
            {"categorie": "eliminatoire", "resume": "Pas de visite, offre éliminée.", "page": 2,
             "extrait": "L'offre d'un candidat qui n'a pas effectué la visite sera éliminée."},
            {"categorie": "penalite", "resume": "500 € par jour de retard.", "page": 2,
             "extrait": "Les pénalités de retard sont de 500 euros… par jour calendaire."},
            {"categorie": "RSE", "resume": "Clause d'insertion de 300 heures.", "page": 2, "extrait": "clause d'insertion de 300 heures minimum"},
        ],
        "remarques": ["Aucun règlement de consultation : la lettre de consultation en tient lieu."],
    }
    rep.update(surcharges)
    return rep


def consultation():
    c = Consultation(dossier="x", pieces=[RC, DPGF])
    c.fiche.objet = Champ(valeur="Prestations concernées", source=SRC, statut=Statut.EXTRAIT)                # faux : l'IA corrige
    c.fiche.date_limite_remise = Champ(valeur="24 février 2025 à 12h00", source=SRC, statut=Statut.EXTRAIT)  # juste : l'IA confirme
    c.lots = [Lot(numero="1", intitule="Lot unique (allotissement non trouvé dans le DCE, à vérifier)")]
    c.pieces_a_fournir = [PieceAFournir(intitule="Mémoire technique", source=SRC, statut=Statut.A_VERIFIER)]
    c.exigences = [Exigence(categorie=CategorieExigence.ELIMINATOIRE, source=SRC,
                            texte="L'offre d'un candidat qui n'a pas effectué la visite sera éliminée."),
                   Exigence(categorie=CategorieExigence.RSE, texte="Les déchets sont triés.", source=SRC)]
    return c


def test_les_deux_lectures_sont_rapprochees():
    c, llm = consultation(), FauxLLM(lecture())
    bilan, cadre = relire_analyse(c, llm)
    f = c.fiche
    assert f.objet.valeur.startswith("Amélioration") and f.objet.valeur_avant == "Prestations concernées"
    assert f.objet.statut == Statut.A_VERIFIER and f.objet.lecture_ia == "corrige" and f.objet.source.page == 1
    assert f.date_limite_remise.lecture_ia == "confirme" and f.date_limite_remise.statut == Statut.EXTRAIT
    assert f.visite_obligatoire.valeur == "oui" and f.visite_obligatoire.lecture_ia == "complete"
    assert f.maitre_ouvrage.valeur is None and "maitre_ouvrage" in bilan.ecartes          # citation inventée : écartée
    assert f.procedure.valeur is None                                                     # valeur vide : ignorée
    assert c.lots[0].intitule == "Lot unique" and c.lots[0].source.fichier == RC.fichier
    # Critères : arbre reconstruit d'après les niveaux, somme vérifiée par l'outil.
    assert [(x.intitule, x.ponderation, x.statut) for x in c.criteres] == [("Valeur technique", 60.0, Statut.EXTRAIT),
                                                                          ("Prix des prestations", 40.0, Statut.EXTRAIT)]
    sous = c.criteres[0].sous_criteres
    assert [x.ponderation for x in sous] == [20.0, 40.0] and sous[0].sous_criteres[0].intitule.startswith("Composition")
    assert c.criteres[0].source.page == 2 and c.criteres[0].methode == "llm"
    # Pièces : une confirmée, une ajoutée, une écartée.
    assert {p.intitule: (p.statut, p.methode) for p in c.pieces_a_fournir} == {
        "Mémoire technique": (Statut.EXTRAIT, "regle"), "Planning prévisionnel détaillé": (Statut.EXTRAIT, "llm")}
    # Vigilances de l'IA en tête, sans doublon avec les règles ; extrait coupé par « … » accepté ; invention écartée.
    assert [(e.categorie.value, e.methode) for e in c.exigences] == [("eliminatoire", "llm"), ("penalite", "llm"), ("RSE", "regle")]
    assert c.exigences[0].resume == "Pas de visite, offre éliminée." and "sera éliminée" in c.exigences[0].texte
    assert len(bilan.ecartes) == 3 and bilan.cout_usd == 0.42 and bilan.pages_envoyees == 2
    assert any("confirmé par l'IA" in j for j in c.journal) and any("remarque" in j and "lettre de consultation" in j for j in c.journal)
    assert "[1] Lettre consultation.pdf p.1" in llm.recu and "12 000" not in llm.recu       # jamais le bordereau de prix
    assert llm.schema is SCHEMA and "date_limite_remise" in llm.consigne and "{rubriques}" not in llm.consigne


def test_ce_que_sie_a_valide_n_est_jamais_touche():
    c = consultation()
    c.fiche.objet.statut = Statut.CORRIGE
    relire_analyse(c, FauxLLM(lecture()))
    assert c.fiche.objet.valeur == "Prestations concernées" and c.fiche.objet.lecture_ia is None


def test_criteres_en_desaccord_ou_incomplets_restent_a_verifier():
    c = consultation()
    c.criteres = [Critere(intitule="Technique", ponderation=50), Critere(intitule="Prix", ponderation=50)]
    bilan, _ = relire_analyse(c, FauxLLM(lecture()))
    assert [x.ponderation for x in c.criteres] == [60.0, 40.0] and all(x.statut == Statut.A_VERIFIER for x in c.criteres)
    assert any("critères de notation (règles : Technique 50" in x for x in bilan.corriges)
    c2 = consultation()
    c2.criteres = [Critere(intitule="Valeur technique", ponderation=60), Critere(intitule="Prix", ponderation=40)]
    bilan2, _ = relire_analyse(c2, FauxLLM(lecture()))
    assert "critères de notation (2)" in bilan2.confirmes and len(c2.criteres[0].sous_criteres) == 2   # détail de l'IA repris
    c3 = consultation()
    relire_analyse(c3, FauxLLM(lecture(criteres=lecture()["criteres"][:4])))                       # le prix manque : somme 60
    assert c3.criteres[0].statut == Statut.A_VERIFIER


def test_lots_en_desaccord_on_ne_retire_rien():
    c = consultation()
    c.lots = [Lot(numero="1", intitule="Electricité", source=SRC), Lot(numero="2", intitule="CVC", source=SRC)]
    lots = [{"numero": "Lot n°3", "intitule": "Désenfumage", "page": 1, "extrait": "désenfumage du parking, 12 rue des Lilas"}]
    bilan, _ = relire_analyse(c, FauxLLM(lecture(lots=lots)))
    assert [l.numero for l in c.lots] == ["1", "2", "3"] and "IA seule" in c.lots[2].intitule and any("lots" in x for x in bilan.corriges)


def test_plan_du_memoire():
    c = consultation()
    regles = [ChapitreCadre("3.2", "Eléments exigés au titre de l'offre", 2, SRC), ChapitreCadre("3.3", "Echantillons", 2, SRC)]
    c.cadre_reponse = SRC
    bilan, cadre = relire_analyse(c, FauxLLM(lecture()), regles)
    assert cadre is None and c.cadre_reponse is None and any("cadre de réponse" in x for x in bilan.corriges)   # le règlement pris pour un cadre
    c = consultation()
    impose = {"impose": True, "page": 2, "chapitres": [{"numero": "1", "titre": "Moyens humains affectés au chantier"},
                                                        {"numero": "2", "titre": "Méthodologie en site occupé"},
                                                        {"numero": "3", "titre": "Chapitre inventé par l'IA"}]}
    bilan, cadre = relire_analyse(c, FauxLLM(lecture(cadre_memoire=impose)))
    assert [ch.titre for ch in cadre] == ["Moyens humains affectés au chantier", "Méthodologie en site occupé"]
    assert c.cadre_reponse.fichier == RC.fichier and any("plan imposé" in x for x in bilan.completes)


def test_ia_absente_ou_en_panne_ne_change_rien():
    c = consultation()
    avant = c.model_dump()
    bilan, _ = relire_analyse(c, AucunLLM())
    assert c.model_dump() == avant and bilan.erreur is None
    llm = FauxLLM(None)
    llm.derniere_erreur = "clé API invalide"
    bilan, _ = relire_analyse(c, llm)
    assert bilan.erreur == "clé API invalide" and c.fiche.objet.valeur == "Prestations concernées"
    assert c.journal[-1].startswith("Lecture par l'IA (faux) impossible")


def test_pages_les_plus_utiles_d_abord():
    cctp = Piece(fichier="CCTP.pdf", type=TypePiece.CCTP, pages=[Page(numero=i, texte="c" * 400) for i in range(1, 6)])
    crt = Piece(fichier="05_Lot_1_CRT.docx", type=TypePiece.ANNEXE, pages=[Page(numero=1, texte="cadre " * 50)])
    plan = Piece(fichier="plan.pdf", type=TypePiece.PLAN, pages=[Page(numero=1, texte="plan")])
    pages = pages_a_lire([cctp, plan, DPGF, crt, RC], 1500)
    assert [p.fichier for p in pages][:3] == [RC.fichier, RC.fichier, crt.fichier]
    assert {p.fichier for p in pages} <= {RC.fichier, crt.fichier, "CCTP.pdf"} and sum(len(p.texte) for p in pages) <= 1500


# --- Règles corrigées après l'essai sur des dossiers réels (09/12/2026) ---------------------------
def test_criteres_nommes_avec_coefficient():
    from sie_tender.f2_exigences import extraire_criteres

    texte = ("4.5 Critères d'attribution\n- CRITERE 1 : Valeur technique (coefficient 60%), jugé à partir des éléments suivants :\n"
             "Sous-critère 1 : Moyens humains et matériels destinés aux études et travaux (30%),\nÉvalué grâce aux éléments suivants :\n"
             "Sous-critère 2 : Méthodologie de réalisation des études et travaux (60%)\nSous-critère 3 : Calendrier directeur (10%)\n"
             "- CRITERE 2 : Prix (coefficient 40%)\n")
    cr = extraire_criteres([Piece(fichier="RC.pdf", type=TypePiece.RC, pages=[Page(numero=10, texte=texte)])])
    assert [(c.intitule, c.ponderation) for c in cr] == [("Valeur technique", 60.0), ("Prix", 40.0)]
    assert [c.ponderation for c in cr[0].sous_criteres] == [30.0, 60.0, 10.0] and cr[0].statut == Statut.EXTRAIT


def test_types_de_pieces_des_dossiers_reels():
    from sie_tender.ingestion import type_de_piece

    assert type_de_piece("2306L - Lettre consultation.pdf", "Madame, Monsieur, ... acte d'engagement ...") == TypePiece.RC
    assert type_de_piece("05_2025-019_Lot_1_CRT.docx", "Règlement de la consultation") == TypePiece.ANNEXE
    assert type_de_piece("RC_2300279_SSI.pdf", "") == TypePiece.RC


def test_reglement_qui_cite_un_cadre_de_reponse_n_est_pas_le_cadre():
    from sie_tender.f6_archives import cadre_reponse
    from sie_tender.f2_exigences import extraire_exigences

    p1 = "3.2 Eléments exigés au titre de l'offre\nLe candidat remplit le cadre de réponse joint au dossier.\n3.3 Echantillons, maquettes ou prototypes\nSans objet."
    p2 = "4.1 Examen des candidatures\nTexte.\n4.2 Interdictions de soumissionner\nTexte.\nLa revalorisation des prix est annuelle."
    rc = Piece(fichier="RC.pdf", type=TypePiece.RC, pages=[Page(numero=1, texte=p1), Page(numero=2, texte=p2)])
    assert cadre_reponse([rc]) == []
    annonce = ("3.2 Offre\nLe mémoire technique comprendra les chapitres suivants :\n1. Moyens humains affectés au chantier\n"
               "2. Méthodologie d'intervention en site occupé\n3. Gestion des déchets de chantier")
    rc2 = Piece(fichier="RC.pdf", type=TypePiece.RC, pages=[Page(numero=1, texte=annonce), Page(numero=2, texte=p2)])
    assert [ch.titre for ch in cadre_reponse([rc2])] == ["Moyens humains affectés au chantier", "Méthodologie d'intervention en site occupé",
                                                         "Gestion des déchets de chantier"]
    assert not [e for e in extraire_exigences([rc]) if e.categorie == CategorieExigence.RSE]      # « revalorisation » n'est pas du RSE


def test_claude_json_avec_schema_puis_sans(monkeypatch):
    from types import SimpleNamespace as NS

    from sie_tender.llm import AnthropicLLM

    monkeypatch.setenv("SIE_LLM_EXTERNE_AUTORISE", "oui")
    appels = []

    class Messages:
        def create(self, **args):
            appels.append(args)
            if "format" in args["output_config"]:
                raise RuntimeError("output_config.format is not supported")
            return NS(stop_reason="end_turn", usage=NS(input_tokens=1000, output_tokens=100), content=[NS(type="text", text='{"champs": []}')])

    llm = AnthropicLLM("claude-sonnet-5-5", client=NS(messages=Messages(), beta=NS(messages=Messages())))
    assert llm.json("Lis.", "pages", schema={"type": "object"}, max_tokens=16000) == {"champs": []}
    assert appels[0]["output_config"]["format"]["type"] == "json_schema" and "format" not in appels[1]["output_config"]
    assert appels[1]["max_tokens"] == 16000 and llm.dernier_cout > 0 and llm.derniere_erreur is None


def test_lots_de_sie_envoyes_avant_les_autres_et_pieces_coupees_signalees():
    """Essai réel du 09/12/2026 (ENS-PSL) : le cahier technique du lot électricité, celui de SIE, n'était pas parti
    vers l'IA parce que celui du lot aménagement avait rempli le plafond."""
    from sie_tender.ia_lecture import pages_a_lire, pages_laissees
    from sie_tender.models import Lot, Page, Piece, TypePiece

    def piece(nom, type_, lot, pages=3, taille=1000):
        return Piece(fichier=nom, type=type_, lot=lot, lisible=True, nb_pages=pages,
                     pages=[Page(numero=i + 1, texte=f"{nom} page {i + 1} " + "x" * taille) for i in range(pages)])

    pieces = [piece("04_Lot_1_CCTP.pdf", TypePiece.CCTP, "1", pages=6), piece("04_Lot_2_CCTP.pdf", TypePiece.CCTP, "2", pages=4),
              piece("00_RC.pdf", TypePiece.RC, None, pages=2), piece("diagnostic plomb.pdf", TypePiece.ANNEXE, None, pages=2)]
    lots = [Lot(numero="1", intitule="Aménagement"), Lot(numero="2", intitule="Electricité / CVC", activites=["CFO"])]
    pages = pages_a_lire(pieces, 9_500, lots)
    ordre = list(dict.fromkeys(p.fichier for p in pages))
    assert ordre[:3] == ["00_RC.pdf", "04_Lot_2_CCTP.pdf", "diagnostic plomb.pdf"]
    laissees = pages_laissees(pieces, pages)
    assert len(laissees) == 1 and laissees[0].startswith("04_Lot_1_CCTP.pdf (1 page(s) sur 6)")
    # Sans lot identifié comme métier de SIE, aucun lot n'est relégué.
    sans = pages_a_lire(pieces, 9_500, [Lot(numero="1", intitule="A"), Lot(numero="2", intitule="B")])
    assert list(dict.fromkeys(p.fichier for p in sans))[1] == "04_Lot_1_CCTP.pdf"


def test_plafond_de_lecture_reglable(monkeypatch):
    from sie_tender.ia_lecture import plafond_lecture

    class Moteur:
        contexte_max = 400_000
        lecture_max = 900_000

    class Petit:
        contexte_max = 24_000

    assert plafond_lecture(Moteur()) == 900_000 and plafond_lecture(Petit()) == 21_600
    monkeypatch.setenv("SIE_LECTURE_MAX_CAR", "500000")
    assert plafond_lecture(Moteur()) == 500_000


def test_reponse_coupee_recuperee():
    """Essai réel du 09/12/2026 (école Planchat) : la réponse de l'IA, trop longue, a été coupée et toute la lecture
    perdue alors qu'elle était payée. On garde désormais tout ce qui est complet."""
    import json

    from sie_tender.llm import _reparer_json

    complet = {"champs": [{"nom": "objet", "valeur": "Modernisation du SSI, école \"Planchat\" {lot 1}", "page": 4, "extrait": "a, b"}],
               "lots": [{"numero": "1", "intitule": "Lot unique"}],
               "vigilances": [{"categorie": "penalite", "resume": "500 € par jour"}, {"categorie": "planning", "resume": "45 jours"}],
               "remarques": ["Visite conseillée, pas obligatoire"]}
    texte = json.dumps(complet, ensure_ascii=False)
    recupere = _reparer_json(texte[:texte.index("45 jours")])
    assert recupere["champs"] == complet["champs"] and recupere["lots"] == complet["lots"]
    assert recupere["vigilances"][0] == complet["vigilances"][0] and "remarques" not in recupere
    # Le dernier élément, coupé, reste incomplet : sans extrait vérifiable, la relecture l'écarte d'elle-même.
    assert recupere["vigilances"][1:] in ([], [{"categorie": "planning"}])
    # Quelle que soit la coupure, le résultat est un objet lisible, jamais plus riche que l'original, ou rien.
    for i in range(1, len(texte)):
        obj = _reparer_json(texte[:i])
        assert obj is None or (isinstance(obj, dict) and set(obj) <= set(complet))
    assert _reparer_json("pas de json") is None


def test_lecture_longue_en_continu_et_reponse_coupee_signalee(monkeypatch):
    from types import SimpleNamespace

    from sie_tender.llm import AnthropicLLM

    monkeypatch.setenv("SIE_LLM_EXTERNE_AUTORISE", "oui")
    appels = []

    class Flux:
        def __init__(self, rep):
            self.rep = rep

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def get_final_message(self):
            return self.rep

    class Messages:
        def create(self, **kw):
            appels.append("create")
            return SimpleNamespace(content=[SimpleNamespace(type="text", text='{"a": 1}')], stop_reason="end_turn", usage=None)

        def stream(self, **kw):
            appels.append(("stream", kw["max_tokens"]))
            return Flux(SimpleNamespace(content=[SimpleNamespace(type="text", text='{"lots": [{"numero": "1"}, {"numero": "2"')],
                                        stop_reason="max_tokens", usage=None))

    llm = AnthropicLLM(client=SimpleNamespace(messages=Messages()))
    llm._fallback = False
    monkeypatch.setattr(llm, "cout", lambda usage: 0.0)
    assert llm.json("consigne", "contenu", max_tokens=4000) == {"a": 1} and appels == ["create"]
    assert llm.json("consigne", "contenu", max_tokens=40000) == {"lots": [{"numero": "1"}]}
    assert appels[-1] == ("stream", 40000) and llm.reponse_coupee is True
