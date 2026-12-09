import email
import json
import os
from datetime import date
from email import policy
from email.message import EmailMessage
from email.utils import parseaddr
from io import BytesIO
from urllib.parse import unquote_plus

from . import commentaire, core, excel


def _lire(s3, bucket, cle):
    try:
        return s3.get_object(Bucket=bucket, Key=cle)["Body"].read()
    except KeyError:
        return None
    except Exception as e:
        if getattr(e, "response", {}).get("Error", {}).get("Code") in ("NoSuchKey", "404"):
            return None
        raise


def _texte(brut):
    try:
        return brut.decode("utf-8-sig")
    except UnicodeDecodeError:
        return brut.decode("latin-1")


def _journal(**k):
    print(json.dumps(k, ensure_ascii=False))


def refus_mail(msg, expediteurs):
    if msg.get("Auto-Submitted", "no").strip().lower() != "no":
        return "silence"
    de = parseaddr(msg.get("From", ""))[1].lower()
    if msg.get_content_type() == "multipart/report" or de.startswith(("mailer-daemon", "postmaster")) \
            or msg.get("Return-Path", "").strip() == "<>":
        return "silence"
    autorises = [x.strip().lower() for x in expediteurs.split(",") if x.strip()]
    if not any(de == a or (a.startswith("@") and de.endswith(a)) for a in autorises):
        return f"expéditeur non autorisé : {de}"
    if msg.get("X-SES-Virus-Verdict", "").upper() != "PASS":
        return "verdict antivirus SES non PASS"
    if msg.get("X-SES-Spam-Verdict", "").upper() != "PASS":
        return "verdict antispam SES non PASS"
    auth = " ".join(msg.get_all("Authentication-Results", [])).lower()
    if "dmarc=pass" not in auth or not ("spf=pass" in auth or "dkim=pass" in auth):
        return "authentification SPF/DKIM/DMARC en échec"
    return ""


def pieces_csv(s3, bucket, cle, expediteurs):
    nom = cle.rsplit("/", 1)[-1]
    if nom == "AMAZON_SES_SETUP_NOTIFICATION":
        return []
    if cle.startswith("depot/manuel/"):
        return [_texte(_lire(s3, bucket, cle))] if nom.lower().endswith(".csv") else []
    if not cle.startswith("depot/mail/"):
        return []
    msg = email.message_from_bytes(_lire(s3, bucket, cle), policy=policy.default)
    refus = refus_mail(msg, expediteurs)
    if refus:
        if refus != "silence":
            _journal(mail_rejete=cle, motif=refus)
        return []
    return [_texte(p.get_payload(decode=True)) for p in msg.iter_attachments()
            if (p.get_filename() or "").lower().endswith(".csv")]


def envoyer(ses, env, sujet, corps, piece=None):
    dest = [x.strip() for x in env["DESTINATAIRES"].split(",") if x.strip()]
    m = EmailMessage()
    m["From"], m["To"], m["Subject"] = env["EXPEDITEUR"], ", ".join(dest), sujet
    m.set_content(corps)
    if piece:
        m.add_attachment(piece[1], maintype="application",
                         subtype="vnd.openxmlformats-officedocument.spreadsheetml.sheet", filename=piece[0])
    ses.send_email(FromEmailAddress=env["EXPEDITEUR"], Destination={"ToAddresses": dest},
                   Content={"Raw": {"Data": m.as_bytes()}})


def traiter(s3, ses, bedrock, env, mois, config, taux, prompt):
    bucket = env["BUCKET"]
    textes = {}
    for m in (core.mois_precedent(mois), mois):
        for d in sorted(config):
            brut = _lire(s3, bucket, f"entrant/{d}/{m}.csv")
            if brut is not None:
                textes[f"{d}/{m}"] = _texte(brut)
    if not all(f"{d}/{mois}" in textes for d in config):
        return None
    empreintes = {k: core.empreinte(t, config) for k, t in textes.items()}
    empreintes["taux"] = json.dumps(sorted([k[0], k[1], str(v[0])] for k, v in taux.items()
                                           if k[0] in (core.mois_precedent(mois), mois)))
    etat = json.loads(_lire(s3, bucket, f"sortie/{mois}/etat.json") or b'{"version": 0, "empreintes": {}}')
    if etat["empreintes"] == empreintes:
        return None
    version = etat["version"] + 1
    r = core.rapport(core.consolider(list(textes.values()), config, taux), mois)
    com = commentaire.rediger(r["faits"], prompt, commentaire.appel_bedrock(bedrock, env["MODEL_ID"]), "Bedrock")
    buf = BytesIO()
    excel.ecrire(r, com, version, buf)
    nom = f"reporting_{mois}_v{version}.xlsx"
    s3.put_object(Bucket=bucket, Key=f"sortie/{mois}/faits.json",
                  Body=json.dumps(r["faits"], ensure_ascii=False, indent=2).encode())
    s3.put_object(Bucket=bucket, Key=f"sortie/{mois}/{nom}", Body=buf.getvalue())
    statut = r["synthese"]["statut"]
    sujet = f"Reporting portefeuille {mois} - version {version}" + (" (annule et remplace)" if version > 1 else "") \
        + (" - total partiel" if statut == "partiel" else "")
    corps = (f"Projet de reporting {mois}, version {version}{', annule et remplace la version précédente' if version > 1 else ''}.\n"
             f"Total {statut} : {commentaire.fmt(r['synthese']['total'])} EUR.\n\n"
             f"Projet de commentaire ({com['origine']}, contrôle : {com['controle']}) :\n"
             + "\n".join(f"{i}. {p}" for i, p in enumerate(com["phrases"], 1))
             + "\n\nÀ relire avant diffusion. Détail dans le fichier Excel joint.\n")
    envoyer(ses, env, sujet, corps, (nom, buf.getvalue()))
    s3.put_object(Bucket=bucket, Key=f"sortie/{mois}/etat.json",
                  Body=json.dumps({"version": version, "empreintes": empreintes}).encode())
    _journal(rapport=mois, version=version, statut=statut, controle=com["controle"], erreurs_llm=com["erreurs"])
    return version


def relancer(s3, ses, env, config, aujourdhui):
    mois = core.mois_precedent(aujourdhui.strftime("%Y-%m"))
    manquants = [d for d in sorted(config) if _lire(s3, env["BUCKET"], f"entrant/{d}/{mois}.csv") is None]
    if manquants:
        envoyer(ses, env, f"Reporting {mois} : fichier manquant (dépositaire {', '.join(manquants)})",
                f"Au {aujourdhui.isoformat()}, aucun fichier reçu pour {mois} du ou des dépositaires "
                f"{', '.join(manquants)}. Le rapport ne sera produit qu'à réception des deux fichiers.\n")
    return {"relance": mois, "manquants": manquants}


def handler(event, context=None, s3=None, ses=None, bedrock=None, aujourdhui=None):
    if s3 is None:
        import boto3
        s3, ses, bedrock = boto3.client("s3"), boto3.client("sesv2"), boto3.client("bedrock-runtime")
    env, bucket = os.environ, os.environ["BUCKET"]
    config = json.loads(_lire(s3, bucket, "config/depositaires.json"))
    if event.get("action") == "relance":
        return relancer(s3, ses, env, config, aujourdhui or date.today())
    taux = core.lire_taux(_texte(_lire(s3, bucket, "config/taux.csv")))
    prompt = _texte(_lire(s3, bucket, "config/prompt.txt"))
    touches = set()
    for rec in event.get("Records", []):
        cle = unquote_plus(rec["s3"]["object"]["key"])
        for texte in pieces_csv(s3, rec["s3"]["bucket"]["name"], cle, env.get("EXPEDITEURS", "")):
            dep, par_mois = core.decouper_par_mois(texte, config)
            if dep is None:
                _journal(fichier_ignore=cle, motif="en-tête non reconnu")
                continue
            for m, t in par_mois.items():
                s3.put_object(Bucket=bucket, Key=f"entrant/{dep}/{m}.csv", Body=t.encode())
                touches.add(m)
    versions = {}
    for m in sorted(touches | {core.mois_suivant(m) for m in touches}):
        v = traiter(s3, ses, bedrock, env, m, config, taux, prompt)
        if v:
            versions[m] = v
    return {"mois_traites": sorted(touches), "rapports": versions}
