import csv
import hashlib
import io
import json
from datetime import datetime
from decimal import Decimal
from pathlib import Path

CLASSES = ("Actions", "Obligations")


def charger_config(dossier):
    dossier = Path(dossier)
    config = json.loads((dossier / "depositaires.json").read_text("utf-8"))
    return config, lire_taux((dossier / "taux.csv").read_text("utf-8"))


def lire_taux(texte):
    return {(r["mois"].strip(), r["devise"].strip()): (nombre(r["taux_eur"]), r["source"].strip())
            for r in csv.DictReader(io.StringIO(texte.lstrip("﻿")))}


def nombre(s):
    return Decimal(s.strip().replace(" ", "").replace(" ", "").replace(",", "."))


def _date(s):
    for f in ("%Y-%m-%d", "%d/%m/%Y"):
        try:
            return datetime.strptime(s.strip(), f).date().isoformat()
        except ValueError:
            pass
    raise ValueError(f"date illisible : {s}")


def mois_precedent(mois):
    a, m = map(int, mois.split("-"))
    return f"{a - 1}-12" if m == 1 else f"{a}-{m - 1:02d}"


def mois_suivant(mois):
    a, m = map(int, mois.split("-"))
    return f"{a + 1}-01" if m == 12 else f"{a}-{m + 1:02d}"


def detecter(texte, config):
    entete = texte.lstrip("﻿").partition("\n")[0].strip()
    for dep, c in config.items():
        if {x.strip() for x in entete.split(c["separateur"])} == set(c["colonnes"].values()):
            return dep
    return None


def decouper_par_mois(texte, config):
    dep = detecter(texte, config)
    if dep is None:
        return None, {}
    c = config[dep]
    lignes = texte.lstrip("﻿").splitlines()
    entete = lignes[0]
    i = [x.strip() for x in entete.split(c["separateur"])].index(c["colonnes"]["date"])
    par_mois = {}
    for ligne in lignes[1:]:
        if ligne.strip():
            mois = _date(next(csv.reader([ligne], delimiter=c["separateur"]))[i])[:7]
            par_mois.setdefault(mois, [entete]).append(ligne)
    return dep, {m: "\n".join(v) + "\n" for m, v in par_mois.items()}


def _anomalie(type_, p, motif):
    return {"type": type_, "depositaire": p["depositaire"], "mois": p["mois"], "date": p["date"],
            "identifiant": p["identifiant"], "classe": p["classe"], "montant": p["valeur"],
            "devise": p["devise"], "motif": motif}


def lire(texte, config):
    dep = detecter(texte, config)
    if dep is None:
        raise ValueError("en-tête de fichier non reconnu")
    c, col = config[dep], config[dep]["colonnes"]
    lignes, anomalies, vues = [], [], set()
    for row in csv.DictReader(io.StringIO(texte.lstrip("﻿")), delimiter=c["separateur"]):
        row = {k.strip(): (v or "").strip() for k, v in row.items()}
        brut = tuple(row.values())
        if not any(brut):
            continue
        date = _date(row[col["date"]])
        p = {"date": date, "mois": date[:7], "identifiant": row[col["identifiant"]],
             "classe": c["classes"].get(row[col["classe"]]), "valeur": nombre(row[col["valeur"]]),
             "devise": row[col["devise"]].upper(), "depositaire": dep}
        if brut in vues:
            anomalies.append(_anomalie("doublon", p, "ligne strictement identique présente en double, comptée une fois"))
        elif p["classe"] is None:
            anomalies.append(_anomalie("classe_inconnue", p, f"classe inconnue « {row[col['classe']]} », ligne exclue"))
        else:
            lignes.append(p)
        vues.add(brut)
    return dep, lignes, anomalies


def empreinte(texte, config):
    _, lignes, anomalies = lire(texte, config)
    cles = sorted(json.dumps([p["date"], p["identifiant"], p["classe"], str(p.get("valeur", p.get("montant"))), p["devise"]])
                  for p in lignes + anomalies)
    return hashlib.sha256("\n".join(cles).encode()).hexdigest()


def consolider(textes, config, taux):
    lignes, anomalies, presence = [], [], {}
    for texte in textes:
        dep, l, a = lire(texte, config)
        lignes += l
        anomalies += a
        for p in l + a:
            presence.setdefault(p["mois"], set()).add(dep)
    for p in lignes:
        t = taux.get((p["mois"], p["devise"])) or ((Decimal(1), "convention") if p["devise"] == "EUR" else None)
        p["taux"], p["source_taux"] = t or (None, None)
        p["valeur_eur"] = p["valeur"] * t[0] if t else None
        if not t:
            anomalies.append(_anomalie("taux_manquant", p, f"pas de taux {p['devise']} pour {p['mois']}, ligne exclue du total"))
    return {"lignes": lignes, "anomalies": anomalies, "presence": presence, "depositaires": sorted(config)}


def complet(conso, mois):
    return conso["presence"].get(mois, set()) >= set(conso["depositaires"])


def synthese(conso, mois):
    ls = [p for p in conso["lignes"] if p["mois"] == mois]
    ok = [p for p in ls if p["valeur_eur"] is not None]
    classes = {c: sum((p["valeur_eur"] for p in ok if p["classe"] == c), Decimal(0)) for c in CLASSES}
    total = sum(classes.values(), Decimal(0))
    return {"mois": mois, "total": total, "classes": classes,
            "parts": {c: v / total * 100 if total else Decimal(0) for c, v in classes.items()},
            "statut": "partiel" if len(ok) < len(ls) else "complet",
            "depositaires": sorted(conso["presence"].get(mois, ())),
            "date_arrete": max((p["date"] for p in ls), default=None)}


def _par_ligne(conso, mois):
    r = {}
    for p in conso["lignes"]:
        if p["mois"] != mois:
            continue
        k = (p["depositaire"], p["identifiant"])
        if k in r:
            q = r[k]
            q["valeur"] += p["valeur"]
            q["valeur_eur"] = None if None in (q["valeur_eur"], p["valeur_eur"]) else q["valeur_eur"] + p["valeur_eur"]
        else:
            r[k] = dict(p)
    return r


def ecarts_lignes(conso, mois):
    avant, apres = _par_ligne(conso, mois_precedent(mois)), _par_ligne(conso, mois)
    res = []
    for k in sorted(avant.keys() | apres.keys()):
        p0, p1 = avant.get(k), apres.get(k)
        p = p1 or p0
        e = {"depositaire": k[0], "identifiant": k[1], "classe": p["classe"], "devise": p["devise"],
             "avant": p0 and p0["valeur_eur"], "apres": p1 and p1["valeur_eur"],
             "ecart": None, "effet_valeur": None, "effet_change": None}
        statut = [s for s, c in (("nouvelle", p0 is None), ("sortie", p1 is None),
                                 ("exclue de la comparaison", any(q and q["valeur_eur"] is None for q in (p0, p1)))) if c]
        if not statut:
            statut = ["comparée"]
            e["ecart"] = p1["valeur_eur"] - p0["valeur_eur"]
            if p1["devise"] == p0["devise"] != "EUR":
                e["effet_valeur"] = (p1["valeur"] - p0["valeur"]) * p0["taux"]
                e["effet_change"] = p1["valeur"] * (p1["taux"] - p0["taux"])
            else:
                e["effet_valeur"], e["effet_change"] = e["ecart"], Decimal(0)
        elif statut == ["nouvelle"]:
            e["ecart"] = p1["valeur_eur"]
        elif statut == ["sortie"]:
            e["ecart"] = -p0["valeur_eur"]
        e["statut"] = ", ".join(statut)
        res.append(e)
    return res


def _jsonable(x):
    if isinstance(x, Decimal):
        return int(x) if x == x.to_integral_value() else float(round(x, 2))
    if isinstance(x, set):
        return sorted(x)
    raise TypeError(type(x))


def _pct(e, base):
    return e / base * 100 if base else Decimal(0)


def rapport(conso, mois):
    prec = mois_precedent(mois)
    s = synthese(conso, mois)
    s0 = synthese(conso, prec) if complet(conso, prec) else None
    v = {"total": s["total"]}
    for c in CLASSES:
        v[c.lower()], v[c.lower() + "_part"] = s["classes"][c], s["parts"][c]
    if s0:
        v["total_ecart"] = s["total"] - s0["total"]
        v["total_ecart_pct"] = _pct(v["total_ecart"], s0["total"])
        for c in CLASSES:
            e = s["classes"][c] - s0["classes"][c]
            v[c.lower() + "_ecart"], v[c.lower() + "_ecart_pct"] = e, _pct(e, s0["classes"][c])
    anciens = {(p["depositaire"], p["identifiant"]) for p in conso["lignes"] if p["mois"] == prec}
    anomalies = [a for a in conso["anomalies"] if a["mois"] == mois]
    alertes = [{"type": a["type"], "depositaire": a["depositaire"], "identifiant": a["identifiant"],
                "montant": a["montant"], "devise": a["devise"], "motif": a["motif"],
                "nouvelle": bool(s0) and (a["depositaire"], a["identifiant"]) not in anciens} for a in anomalies]
    faits = {"mois": mois, "mois_precedent": prec if s0 else None, "date_arrete": s["date_arrete"],
             "statut": s["statut"], "depositaires": s["depositaires"], "valeurs": v, "alertes": alertes,
             "hausse_sous_estimee": any(a["type"] == "taux_manquant" and a["nouvelle"] for a in alertes)
             and v.get("total_ecart", 0) > 0}
    return {"mois": mois, "synthese": s, "synthese_precedente": s0,
            "lignes": [p for p in conso["lignes"] if p["mois"] == mois], "anomalies": anomalies,
            "ecarts_lignes": ecarts_lignes(conso, mois) if s0 else [],
            "faits": json.loads(json.dumps(faits, default=_jsonable))}
