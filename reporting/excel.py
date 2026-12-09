import xlsxwriter

from .core import CLASSES


def _n(x):
    return None if x is None else float(x)


def _table(ws, ligne, entetes, lignes, f):
    ws.write_row(ligne, 0, entetes, f["entete"])
    for i, valeurs in enumerate(lignes, ligne + 1):
        for j, (val, style) in enumerate(valeurs):
            if val is not None:
                ws.write(i, j, val, f.get(style))
    ws.set_column(0, len(entetes) - 1, 16)
    return ligne + len(lignes) + 2


def ecrire(r, commentaire, version, cible):
    wb = xlsxwriter.Workbook(cible, {"in_memory": True})
    f = {"titre": wb.add_format({"bold": True, "font_size": 14}), "gras": wb.add_format({"bold": True}),
         "entete": wb.add_format({"bold": True, "bg_color": "#DDEBF7", "border": 1, "text_wrap": True}),
         "eur": wb.add_format({"num_format": "#,##0"}), "pct": wb.add_format({"num_format": "0.0%"}),
         "taux": wb.add_format({"num_format": "0.0000"}), "alerte": wb.add_format({"font_color": "#C00000", "bold": True}),
         "texte": wb.add_format({"text_wrap": True, "valign": "top"})}
    s, s0 = r["synthese"], r["synthese_precedente"]

    ws = wb.add_worksheet("Synthèse")
    ws.write(0, 0, f"Reporting portefeuille {r['mois']} - version {version}", f["titre"])
    if version > 1:
        ws.write(1, 0, f"Annule et remplace la version {version - 1}", f["alerte"])
    ws.write(2, 0, "Statut du total")
    ws.write(2, 1, s["statut"], f["alerte"] if s["statut"] == "partiel" else f["gras"])
    ws.write(3, 0, "Dépositaires")
    ws.write(3, 1, ", ".join(s["depositaires"]))
    entetes = ["Classe", f"{r['mois']} (EUR)", "Part"]
    if s0:
        entetes += [f"{s0['mois']} (EUR)", "Part", "Écart (EUR)", "Écart (%)"]
    lignes = []
    for c in (*CLASSES, "Total"):
        val = s["total"] if c == "Total" else s["classes"][c]
        lig = [(c, "gras" if c == "Total" else None), (_n(val), "eur"),
               (1.0 if c == "Total" else _n(s["parts"][c]) / 100, "pct")]
        if s0:
            av = s0["total"] if c == "Total" else s0["classes"][c]
            lig += [(_n(av), "eur"), (1.0 if c == "Total" else _n(s0["parts"][c]) / 100, "pct"),
                    (_n(val - av), "eur"), (_n((val - av) / av) if av else None, "pct")]
        lignes.append(lig)
    _table(ws, 5, entetes, lignes, f)
    ws.set_column(0, 0, 22)

    ws = wb.add_worksheet("Écarts")
    _table(ws, 0, ["Dépositaire", "Identifiant", "Classe", "Devise", "Avant (EUR)", "Après (EUR)",
                   "Écart (EUR)", "Effet valeur", "Effet change", "Statut"],
           [[(e["depositaire"], None), (e["identifiant"], None), (e["classe"], None), (e["devise"], None),
             (_n(e["avant"]), "eur"), (_n(e["apres"]), "eur"), (_n(e["ecart"]), "eur"),
             (_n(e["effet_valeur"]), "eur"), (_n(e["effet_change"]), "eur"), (e["statut"], None)]
            for e in r["ecarts_lignes"]] or [[("Pas de mois précédent complet", None)]], f)

    ws = wb.add_worksheet("Positions")
    _table(ws, 0, ["Date", "Dépositaire", "Identifiant", "Classe", "Valeur", "Devise", "Taux EUR",
                   "Source du taux", "Valeur (EUR)", "Statut"],
           [[(p["date"], None), (p["depositaire"], None), (p["identifiant"], None), (p["classe"], None),
             (_n(p["valeur"]), "eur"), (p["devise"], None), (_n(p["taux"]), "taux"), (p["source_taux"], None),
             (_n(p["valeur_eur"]), "eur"), ("incluse" if p["valeur_eur"] is not None else "exclue", None)]
            for p in r["lignes"]], f)

    ws = wb.add_worksheet("Anomalies")
    _table(ws, 0, ["Type", "Dépositaire", "Date", "Identifiant", "Montant", "Devise", "Motif"],
           [[(a["type"], None), (a["depositaire"], None), (a["date"], None), (a["identifiant"], None),
             (_n(a["montant"]), "eur"), (a["devise"], None), (a["motif"], None)]
            for a in r["anomalies"]] or [[("Aucune anomalie", None)]], f)
    ws.set_column(6, 6, 60)

    ws = wb.add_worksheet("Commentaire")
    ws.set_column(0, 0, 22)
    ws.set_column(1, 1, 110, f["texte"])
    ws.write(0, 0, "Projet de commentaire à relire", f["titre"])
    for i, p in enumerate(commentaire["phrases"], 2):
        ws.write(i, 0, f"Phrase {i - 1}", f["gras"])
        ws.write(i, 1, p, f["texte"])
    infos = [("Origine", commentaire["origine"]), ("Contrôle", commentaire["controle"]),
             ("Tentatives LLM", commentaire["tentatives"]),
             ("Erreurs du contrôle", "\n".join(commentaire["erreurs"]) or "aucune")]
    for i, (k, val) in enumerate(infos, 6):
        ws.write(i, 0, k, f["gras"])
        ws.write(i, 1, val, f["texte"])
    wb.close()
