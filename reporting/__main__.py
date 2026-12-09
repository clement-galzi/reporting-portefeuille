import argparse
import json
import os
from pathlib import Path

from . import commentaire, core, excel
from .commentaire import fmt


def _ecart(e, pct=None):
    return f"{'+' if e >= 0 else '-'}{fmt(abs(e))}" + (f" ({'+' if e >= 0 else '-'}{fmt(abs(pct), 1)} %)" if pct is not None else "")


def resume(r, com):
    s, v = r["synthese"], r["faits"]["valeurs"]
    lignes = [f"{r['mois']} : total {s['statut']}, dépositaires {', '.join(s['depositaires'])}"]
    for c in ("actions", "obligations", "total"):
        ligne = f"  {c.capitalize():<12}{fmt(v[c]):>12} EUR"
        ligne += f"  {fmt(v[c + '_part'], 1):>5} %" if c != "total" else " " * 10
        if c + "_ecart" in v:
            ligne += f"   écart {_ecart(v[c + '_ecart'], v[c + '_ecart_pct'])}"
        lignes.append(ligne)
    for e in r["ecarts_lignes"]:
        detail = _ecart(e["ecart"]) if e["ecart"] is not None else "-"
        if e["devise"] != "EUR" and e["effet_valeur"] is not None:
            detail += f" dont effet valeur {_ecart(e['effet_valeur'])}, effet change {_ecart(e['effet_change'])}"
        lignes.append(f"  {e['identifiant']:<6}{e['statut']:<36}{detail}")
    for a in r["anomalies"]:
        lignes.append(f"  ANOMALIE {a['type']} {a['identifiant']} ({fmt(a['montant'])} {a['devise']}) : {a['motif']}")
    lignes.append(f"  Commentaire - {com['origine']} - contrôle : {com['controle']}")
    lignes += [f"    {i}. {p}" for i, p in enumerate(com["phrases"], 1)]
    return "\n".join(lignes)


def main():
    ap = argparse.ArgumentParser(prog="python -m reporting")
    ap.add_argument("fichiers", nargs="+")
    ap.add_argument("--out", default="sortie")
    ap.add_argument("--llm", choices=("simule", "bedrock"), default="simule")
    ap.add_argument("--config", default="config")
    ap.add_argument("--prompt", default="prompt.txt")
    a = ap.parse_args()
    config, taux = core.charger_config(a.config)
    conso = core.consolider([Path(f).read_text("utf-8-sig") for f in a.fichiers], config, taux)
    if a.llm == "bedrock":
        import boto3
        appel, origine = commentaire.appel_bedrock(boto3.client("bedrock-runtime"), os.environ["MODEL_ID"]), "Bedrock"
    else:
        appel, origine = commentaire.appel_simule, "simulé"
    prompt = Path(a.prompt).read_text("utf-8")
    for mois in sorted(conso["presence"]):
        if not core.complet(conso, mois):
            print(f"{mois} : pas de rapport, dépositaire manquant")
            continue
        r = core.rapport(conso, mois)
        com = commentaire.rediger(r["faits"], prompt, appel, origine)
        d = Path(a.out) / mois
        d.mkdir(parents=True, exist_ok=True)
        (d / "faits.json").write_text(json.dumps(r["faits"], ensure_ascii=False, indent=2), "utf-8")
        excel.ecrire(r, com, 1, str(d / f"reporting_{mois}.xlsx"))
        print(resume(r, com) + "\n")


main()
