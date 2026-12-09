import json
import re
from decimal import ROUND_HALF_UP, Decimal

EXEMPLE = {
    "phrases": [
        "Au 31 octobre 2026, le total partiel, qui exclut faute de taux la nouvelle ligne B103 (50 000 GBP), "
        "gagne 80 000 EUR (+6,8 %) pour atteindre 1 260 000 EUR, une hausse donc sous-estimée.",
        "Sur ce total partiel, la poche actions gagne 100 000 EUR pour atteindre 880 000 EUR, soit 69,8 %, "
        "tandis que les obligations perdent 20 000 EUR pour s'établir à 380 000 EUR, soit 30,2 %.",
        "La ligne B101 (250 000 USD), présente en double chez le dépositaire B, a été comptée une seule fois, "
        "et le total reste partiel tant que le taux GBP de B103 (50 000 GBP) n'est pas fourni.",
    ],
    "affirmations": [
        {"phrase": 1, "cle_fait": "total_ecart", "valeur_citee": 80000, "sens": "hausse"},
        {"phrase": 1, "cle_fait": "total_ecart_pct", "valeur_citee": 6.8, "sens": "hausse"},
        {"phrase": 1, "cle_fait": "total", "valeur_citee": 1260000, "sens": None},
        {"phrase": 2, "cle_fait": "actions_ecart", "valeur_citee": 100000, "sens": "hausse"},
        {"phrase": 2, "cle_fait": "actions", "valeur_citee": 880000, "sens": None},
        {"phrase": 2, "cle_fait": "actions_part", "valeur_citee": 69.8, "sens": None},
        {"phrase": 2, "cle_fait": "obligations_ecart", "valeur_citee": 20000, "sens": "baisse"},
        {"phrase": 2, "cle_fait": "obligations", "valeur_citee": 380000, "sens": None},
        {"phrase": 2, "cle_fait": "obligations_part", "valeur_citee": 30.2, "sens": None},
    ],
}

MOIS = ("janvier", "février", "mars", "avril", "mai", "juin", "juillet", "août",
        "septembre", "octobre", "novembre", "décembre")
HAUSSE = r"\b(gagnent|gagne|progressent|progresse|augmentent|augmente|montent|monte)\b"
BAISSE = r"\b(perdent|perd|reculent|recule|baissent|baisse|diminuent|diminue)\b"
ROLES = {"ecart": HAUSSE + "|" + BAISSE,
         "niveau": r"(atteindre|atteint|atteignent|s'établir à|s'établit à|s'établissent à)",
         "part": r"\bsoit\b"}
MOTIFS = {"doublon": ("double", "doublon"), "taux_manquant": ("taux", "exclu", "non convertie"),
          "classe_inconnue": ("classe",)}
INTERDITS = r"\b(achet\w*|achat\w*|vendre|vendez|vendons|vente\w*|renforc\w*|all[eéè]g\w*)"
DATES = re.compile(r"\b(?:1er|\d{1,2})?\s*(?:" + "|".join(MOIS) + r")\s+\d{4}|\b\d{4}-\d{2}(?:-\d{2})?\b|\b\d{1,2}/\d{1,2}/\d{4}\b")
NOMBRE = re.compile(r"(?<![\w,.])([+\-−]?)(\d{1,3}(?: \d{3})+|\d+)(?:,(\d+))?(?!\w)(?:\s*(%|€|[A-Z]{3}\b))?")


def fmt(x, dec=None):
    d = Decimal(str(x))
    if dec is None:
        dec = 0 if d == d.to_integral_value() else 2
    q = d.quantize(Decimal(1).scaleb(-dec), ROUND_HALF_UP)
    return f"{q:,.{dec}f}".replace(",", " ").replace(".", ",")


def date_fr(iso):
    a, m, j = map(int, iso.split("-"))
    return f"{'1er' if j == 1 else j} {MOIS[m - 1]} {a}"


def _norm(t):
    return t.replace(" ", " ").replace(" ", " ").replace("’", "'")


def _propositions(phrase):
    return [p for p in re.split(r";|,\s+tandis que\s|,\s+et\s", phrase) if p.strip()]


def _nature(cle):
    for suffixe in ("_ecart_pct", "_ecart", "_part"):
        if cle.endswith(suffixe):
            return suffixe[1:]
    return "niveau"


def _est_pct(cle):
    return _nature(cle) in ("ecart_pct", "part")


def _egal(cle, a, b):
    a, b = abs(Decimal(str(a))), abs(Decimal(str(b)))
    return abs(a - b) <= Decimal("0.05") if _est_pct(cle) else a == b


def _nombres(clause):
    for m in NOMBRE.finditer(clause):
        if m.group(4) and m.group(4) not in ("%", "€", "EUR"):
            continue
        yield {"valeur": Decimal(m.group(2).replace(" ", "") + "." + (m.group(3) or "0")),
               "signe": m.group(1), "pct": m.group(4) == "%", "debut": m.start(), "fin": m.end(),
               "texte": m.group(0).strip()}


def _role(prefixe, pct):
    if pct and prefixe.rstrip().endswith("("):
        return "ecart_pct"
    role, fin = None, -1
    for r, rx in ROLES.items():
        for m in re.finditer(rx, prefixe):
            if m.end() > fin:
                role, fin = r, m.end()
    return role


def _signe(x):
    return (x > 0) - (x < 0)


def _verifier(cle, nb, clause, valeurs):
    sujet = cle.split("_")[0]
    racine = {"total": "total", "actions": "action", "obligations": "obligation"}[sujet]
    autre = {"actions": "obligation", "obligations": "action"}.get(sujet)
    if racine not in clause or (autre and autre in clause):
        return f"sujet de la proposition incohérent avec {cle}"
    role, nature = _role(clause[:nb["debut"]], nb["pct"]), _nature(cle)
    if role and not (nature == role or (role == "ecart" and nature == "ecart_pct")):
        return f"rôle « {role} » incohérent avec {cle}"
    if nature.startswith("ecart"):
        s = _signe(valeurs[cle])
        if (s > 0 and re.search(BAISSE, clause)) or (s < 0 and re.search(HAUSSE, clause)):
            return f"verbe de sens contraire au signe de {cle}"
        if nb["signe"] and (nb["signe"] == "+") != (s > 0):
            return f"signe contraire à {cle}"
    return ""


def controler(sortie, faits):
    try:
        d = json.loads(sortie) if isinstance(sortie, str) else sortie
        phrases, affirmations = d["phrases"], d["affirmations"]
        assert isinstance(phrases, list) and len(phrases) == 3
        assert all(isinstance(p, str) and p.strip() for p in phrases) and isinstance(affirmations, list)
    except (TypeError, KeyError, ValueError, AssertionError):
        return ["sortie non conforme : JSON invalide ou nombre de phrases différent de 3"]
    v, erreurs, par_phrase = faits["valeurs"], [], {1: [], 2: [], 3: []}
    for a in affirmations:
        cle, n, cite = a.get("cle_fait"), a.get("phrase"), a.get("valeur_citee")
        if cle not in v:
            erreurs.append(f"clé inconnue ou hors du mois commenté : {cle}")
        elif n not in par_phrase:
            erreurs.append(f"numéro de phrase invalide pour {cle} : {n}")
        elif not isinstance(cite, (int, float)) or not _egal(cle, cite, v[cle]):
            erreurs.append(f"phrase {n} : {cle} cité {cite} au lieu de {v[cle]}")
        elif _nature(cle).startswith("ecart") and a.get("sens") != ("baisse", "stable", "hausse")[_signe(v[cle]) + 1]:
            erreurs.append(f"phrase {n} : sens « {a.get('sens')} » incohérent avec {cle}")
        else:
            par_phrase[n].append(a)
    textes = [_norm(p) for p in phrases]
    propositions = []
    for n, phrase in enumerate(textes, 1):
        for m in re.finditer(r"\b\d{4}-\d{2}-\d{2}\b|\b\d{1,2}/\d{1,2}/\d{4}\b", phrase):
            erreurs.append(f"phrase {n} : date « {m.group(0)} » à écrire en toutes lettres (31 octobre 2026)")
        for prop in _propositions(phrase):
            propositions.append(prop)
            c = DATES.sub(lambda m: " " * len(m.group(0)), prop)
            cl = c.lower()
            nombres = list(_nombres(c))
            for i, nb in enumerate(nombres):
                if nb["pct"] and cl[:nb["debut"]].rstrip().endswith("("):
                    p = nombres[i - 1] if i else None
                    if not (p and not p["pct"] and re.fullmatch(r"\s*\(", c[p["fin"]:nb["debut"]])
                            and _role(cl[:p["debut"]], False) == "ecart"):
                        erreurs.append(f"phrase {n} : « {nb['texte']} » entre parenthèses ne suit pas "
                                       "directement un montant de variation")
                cands = [a["cle_fait"] for a in par_phrase[n]
                         if _est_pct(a["cle_fait"]) == nb["pct"] and _egal(a["cle_fait"], nb["valeur"], v[a["cle_fait"]])]
                if not cands:
                    erreurs.append(f"phrase {n} : nombre orphelin ou faux « {nb['texte']} »")
                    continue
                motifs = [_verifier(cle, nb, cl, v) for cle in cands]
                if all(motifs):
                    erreurs.append(f"phrase {n} : « {nb['texte']} » : {motifs[0]}")
        if faits["statut"] == "partiel" and "partiel" not in phrase.lower() and any(
                a["cle_fait"].startswith("total") or a["cle_fait"].endswith("_part") for a in par_phrase[n]):
            erreurs.append(f"phrase {n} : le mot « partiel » manque alors que le total est partiel")
    for al in faits["alertes"]:
        ident, montant = al["identifiant"], f"{fmt(al['montant'])} {al['devise']}"
        avec = [p for p in propositions if re.search(rf"(?<!\w){re.escape(ident)}(?!\w)", p)]
        if not avec:
            erreurs.append(f"alerte {ident} non citée")
            continue
        if not any(montant in p for p in avec):
            erreurs.append(f"alerte {ident} : montant {montant} absent")
        bons = MOTIFS[al["type"]]
        autres = [k for t, ks in MOTIFS.items() if t != al["type"] for k in ks]
        if not any(k in p.lower() for p in avec for k in bons):
            erreurs.append(f"alerte {ident} : motif absent ({' / '.join(bons)})")
        if any(any(k in p.lower() for k in autres) and not any(k in p.lower() for k in bons) for p in avec):
            erreurs.append(f"alerte {ident} : motif erroné")
        for p in avec:
            for m in re.finditer(r"dépositaire\s+([A-Z])\b", p):
                if m.group(1) != al["depositaire"]:
                    erreurs.append(f"alerte {ident} : dépositaire {m.group(1)} cité au lieu de {al['depositaire']}")
    tout = " ".join(textes).lower()
    if faits.get("hausse_sous_estimee") and "sous-estim" not in tout:
        erreurs.append("la hausse doit être qualifiée de « sous-estimée »")
    for m in re.finditer(INTERDITS, tout):
        erreurs.append(f"terme interdit : {m.group(0)}")
    return erreurs


def _mouvement(e, niveau, pluriel, pct=None):
    p = f" ({'+' if e > 0 else '-'}{fmt(abs(pct), 1)} %)" if pct is not None else ""
    if e > 0:
        return f"{'gagnent' if pluriel else 'gagne'} {fmt(e)} EUR{p} pour atteindre {fmt(niveau)} EUR"
    if e < 0:
        return f"{'perdent' if pluriel else 'perd'} {fmt(-e)} EUR{p} pour s'établir à {fmt(niveau)} EUR"
    return f"{'restent stables' if pluriel else 'reste stable'} à {fmt(niveau)} EUR"


def modele(faits):
    v, alertes = faits["valeurs"], faits["alertes"]
    partiel = " partiel" if faits["statut"] == "partiel" else ""
    aff = []

    def cite(n, *cles):
        for cle in cles:
            sens = ("baisse", "stable", "hausse")[_signe(v[cle]) + 1] if _nature(cle).startswith("ecart") else None
            if not (sens == "stable" and _nature(cle).startswith("ecart")):
                aff.append({"phrase": n, "cle_fait": cle, "valeur_citee": abs(v[cle]), "sens": sens})

    if "total_ecart" in v:
        e = v["total_ecart"]
        p1 = (f"Au {date_fr(faits['date_arrete'])}, le total{partiel} "
              f"{_mouvement(e, v['total'], False, v['total_ecart_pct'] if e else None)}"
              f"{', une hausse donc sous-estimée' if faits['hausse_sous_estimee'] else ''}.")
        cite(1, "total_ecart", "total_ecart_pct", "total")
        cl = [_mouvement(v[c + "_ecart"], v[c], c == "obligations") for c in ("actions", "obligations")]
        cite(2, "actions_ecart", "actions", "actions_part", "obligations_ecart", "obligations", "obligations_part")
    else:
        p1 = (f"Au {date_fr(faits['date_arrete'])}, le total{partiel} s'établit à {fmt(v['total'])} EUR, "
              f"sans mois précédent complet pour comparaison.")
        cite(1, "total")
        cl = [f"s'établit à {fmt(v['actions'])} EUR", f"s'établissent à {fmt(v['obligations'])} EUR"]
        cite(2, "actions", "actions_part", "obligations", "obligations_part")
    p2 = (f"Sur ce total{partiel}, la poche actions {cl[0]}, soit {fmt(v['actions_part'], 1)} %, "
          f"tandis que les obligations {cl[1]}, soit {fmt(v['obligations_part'], 1)} %.")
    textes = {"doublon": "est présente en double et n'a été comptée qu'une fois",
              "taux_manquant": "est exclue du total faute de taux de change",
              "classe_inconnue": "est exclue car sa classe d'actifs est inconnue"}
    if alertes:
        p3 = "Points d'attention : " + " ; ".join(
            f"la ligne {a['identifiant']} ({fmt(a['montant'])} {a['devise']}) du dépositaire {a['depositaire']} "
            f"{textes[a['type']]}" for a in alertes) + "."
    else:
        p3 = "Aucune anomalie n'a été relevée dans les fichiers des dépositaires."
    return {"phrases": [p1, p2, p3], "affirmations": aff}


def _json(texte):
    try:
        return json.loads(texte[texte.index("{"):texte.rindex("}") + 1])
    except ValueError:
        return None


def appel_simule(prompt, messages):
    return json.dumps(EXEMPLE, ensure_ascii=False)


def appel_bedrock(client, model_id):
    def appel(prompt, messages):
        r = client.converse(modelId=model_id, system=[{"text": prompt}], messages=messages,
                            inferenceConfig={"maxTokens": 8192})
        return next(b["text"] for b in r["output"]["message"]["content"] if "text" in b)
    return appel


def rediger(faits, prompt, appel, origine):
    messages = [{"role": "user", "content": [{"text": json.dumps(faits, ensure_ascii=False)}]}]
    erreurs, tentatives = [], 0
    for tentatives in (1, 2):
        try:
            texte = appel(prompt, messages)
        except Exception as e:
            erreurs = [f"appel du modèle impossible : {e}"]
            break
        erreurs = controler(_json(texte), faits)
        if not erreurs:
            return {"phrases": _json(texte)["phrases"], "origine": origine, "controle": "conforme",
                    "erreurs": [], "tentatives": tentatives}
        messages += [{"role": "assistant", "content": [{"text": texte}]},
                     {"role": "user", "content": [{"text": "Le contrôle automatique a rejeté ta réponse :\n- "
                                                   + "\n- ".join(erreurs) + "\nCorrige et renvoie uniquement le JSON."}]}]
    repli = modele(faits)
    reste = controler(repli, faits)
    return {"phrases": repli["phrases"], "origine": f"modèle généré par le code (repli après échec : {origine})",
            "controle": "repli " + ("conforme" if not reste else "non conforme : " + " ; ".join(reste)),
            "erreurs": erreurs, "tentatives": tentatives}
