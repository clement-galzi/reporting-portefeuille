import copy
import email
import io
import json
from datetime import date
from decimal import Decimal
from email import policy
from email.message import EmailMessage
from pathlib import Path

import pytest

from reporting import commentaire, core, handler

RACINE = Path(__file__).resolve().parent.parent
A = (RACINE / "data/depositaire_a.csv").read_text("utf-8")
B = (RACINE / "data/depositaire_b.csv").read_text("utf-8")
CONFIG, TAUX = core.charger_config(RACINE / "config")
PROMPT = (RACINE / "prompt.txt").read_text("utf-8")


@pytest.fixture
def octobre():
    return core.rapport(core.consolider([A, B], CONFIG, TAUX), "2026-10")


def test_detection_par_entete():
    assert core.detecter(A, CONFIG) == "A" and core.detecter(B, CONFIG) == "B"
    assert core.detecter("x;y;z\n1;2;3", CONFIG) is None


def test_septembre():
    r = core.rapport(core.consolider([A, B], CONFIG, TAUX), "2026-09")
    v = r["faits"]["valeurs"]
    assert (v["actions"], v["obligations"], v["total"]) == (780000, 400000, 1180000)
    assert round(v["actions_part"], 1) == 66.1 and round(v["obligations_part"], 1) == 33.9
    assert r["faits"]["statut"] == "complet" and "total_ecart" not in v


def test_octobre_partiel_et_gbp_exclue(octobre):
    v = octobre["faits"]["valeurs"]
    assert (v["actions"], v["obligations"], v["total"]) == (880000, 380000, 1260000)
    assert round(v["actions_part"], 1) == 69.8 and round(v["obligations_part"], 1) == 30.2
    assert octobre["faits"]["statut"] == "partiel"
    gbp = [a for a in octobre["faits"]["alertes"] if a["type"] == "taux_manquant"]
    assert gbp == [{"type": "taux_manquant", "depositaire": "B", "identifiant": "B103", "montant": 50000,
                    "devise": "GBP", "motif": gbp[0]["motif"], "nouvelle": True}]
    assert octobre["faits"]["hausse_sous_estimee"] is True


def test_doublon_compte_une_fois(octobre):
    b101 = [p for p in octobre["lignes"] if p["identifiant"] == "B101"]
    assert len(b101) == 1 and b101[0]["valeur_eur"] == Decimal("230000")
    assert [(a["type"], a["identifiant"]) for a in octobre["anomalies"]] == [("doublon", "B101"), ("taux_manquant", "B103")]


def test_ecarts(octobre):
    v = octobre["faits"]["valeurs"]
    assert (v["total_ecart"], round(v["total_ecart_pct"], 1)) == (80000, 6.8)
    assert (v["actions_ecart"], round(v["actions_ecart_pct"], 1)) == (100000, 12.8)
    assert (v["obligations_ecart"], round(v["obligations_ecart_pct"], 1)) == (-20000, -5.0)
    e = {x["identifiant"]: x for x in octobre["ecarts_lignes"]}
    assert (e["B101"]["ecart"], e["B101"]["effet_valeur"], e["B101"]["effet_change"]) == (50000, 45000, 5000)
    assert (e["A001"]["ecart"], e["A002"]["ecart"], e["B102"]["ecart"]) == (50000, -10000, -10000)
    assert e["B103"]["statut"] == "nouvelle, exclue de la comparaison" and e["B103"]["ecart"] is None


def test_completude():
    conso = core.consolider([A], CONFIG, TAUX)
    assert not core.complet(conso, "2026-10")
    assert core.complet(core.consolider([A, B], CONFIG, TAUX), "2026-10")


def test_controle_exemple_valide(octobre):
    assert commentaire.controler(commentaire.EXEMPLE, octobre["faits"]) == []


def _modifie(phrases=(), affirmations=None):
    def f(d):
        for n, avant, apres in phrases:
            assert avant in d["phrases"][n - 1]
            d["phrases"][n - 1] = d["phrases"][n - 1].replace(avant, apres)
        if affirmations:
            affirmations(d["affirmations"])
        return d
    return f


def _cle(cle, **k):
    def f(affs):
        next(a for a in affs if a["cle_fait"] == cle).update(k)
    return f


ERREURS = {
    "69,8 % devient 72 %": _modifie([(2, "69,8 %", "72 %")]),
    "69,8 % attribué aux obligations": _modifie([(2, "soit 69,8 %", "soit X"), (2, "soit 30,2 %", "soit 69,8 %"),
                                                (2, "soit X", "soit 30,2 %")]),
    "perdent devient gagnent": _modifie([(2, "perdent", "gagnent")]),
    "partiel supprimé": _modifie([(1, "le total partiel", "le total")]),
    "B103 omis": _modifie([(1, " la nouvelle ligne B103 (50 000 GBP)", " une ligne"),
                           (3, " de B103 (50 000 GBP)", "")]),
    "motifs inversés": _modifie([(3, "présente en double", "exclue faute de taux"),
                                 (3, "le taux GBP de B103", "le doublon B103")]),
    "dépositaire A au lieu de B": _modifie([(3, "dépositaire B", "dépositaire A")]),
    "sous-estimée supprimé": _modifie([(1, ", une hausse donc sous-estimée", "")]),
    "montant et écart inversés": _modifie([(1, "gagne 80 000 EUR (+6,8 %) pour atteindre 1 260 000 EUR",
                                            "gagne 1 260 000 EUR (+6,8 %) pour atteindre 80 000 EUR")]),
    "780 000 cité pour octobre": _modifie([(2, "880 000", "780 000")], _cle("actions", valeur_citee=780000)),
    "date au format technique": _modifie([(1, "31 octobre 2026", "2026-10-31")]),
    "pourcentage après le niveau": _modifie([(1, "80 000 EUR (+6,8 %) pour atteindre 1 260 000 EUR",
                                              "80 000 EUR pour atteindre 1 260 000 EUR (+6,8 %)")]),
}


@pytest.mark.parametrize("nom", ERREURS)
def test_controle_rejette(nom, octobre):
    sortie = ERREURS[nom](copy.deepcopy(commentaire.EXEMPLE))
    assert commentaire.controler(sortie, octobre["faits"]), nom


def test_controle_json_invalide_et_interdits(octobre):
    assert commentaire.controler("pas du json", octobre["faits"])
    d = copy.deepcopy(commentaire.EXEMPLE)
    d["phrases"][2] += " Il convient de renforcer les actions."
    assert any("interdit" in e for e in commentaire.controler(d, octobre["faits"]))


def test_repli_apres_deux_echecs_et_modele_conforme(octobre):
    appels = []

    def mauvais(prompt, messages):
        appels.append(messages)
        return '{"phrases": ["un"]}'
    com = commentaire.rediger(octobre["faits"], PROMPT, mauvais, "test")
    assert len(appels) == 2 and "rejeté" in appels[1][-1]["content"][0]["text"]
    assert com["origine"].startswith("modèle généré par le code") and com["controle"] == "repli conforme"
    sept = core.rapport(core.consolider([A, B], CONFIG, TAUX), "2026-09")
    assert commentaire.controler(commentaire.modele(sept["faits"]), sept["faits"]) == []


def test_appel_bedrock_ignore_le_raisonnement(octobre):
    class Client:
        def converse(self, **k):
            return {"output": {"message": {"content": [{"reasoningContent": {"reasoningText": {"text": "..."}}},
                                                       {"text": json.dumps(commentaire.EXEMPLE)}]}}}
    appel = commentaire.appel_bedrock(Client(), "global.amazon.ergo-1.0")
    com = commentaire.rediger(octobre["faits"], PROMPT, appel, "Bedrock")
    assert com["origine"] == "Bedrock" and com["controle"] == "conforme"


class FauxS3:
    def __init__(self):
        self.objets = {"config/depositaires.json": (RACINE / "config/depositaires.json").read_bytes(),
                       "config/taux.csv": (RACINE / "config/taux.csv").read_bytes(),
                       "config/prompt.txt": PROMPT.encode()}

    def get_object(self, Bucket, Key):
        return {"Body": io.BytesIO(self.objets[Key])}

    def put_object(self, Bucket, Key, Body):
        assert not Key.startswith("depot/")
        self.objets[Key] = Body


class FauxSES:
    def __init__(self):
        self.envois = []

    def send_email(self, **k):
        self.envois.append(k)


class FauxBedrock:
    def converse(self, **k):
        return {"output": {"message": {"content": [{"text": json.dumps(commentaire.EXEMPLE)}]}}}


def _mail(csv_texte, de="titres@banque-b.fr", **entetes):
    m = EmailMessage()
    m["From"], m["To"], m["Subject"] = de, "reporting@exemple.fr", "Positions"
    m["X-SES-Spam-Verdict"] = m["X-SES-Virus-Verdict"] = "PASS"
    m["Authentication-Results"] = "amazonses.com; spf=pass; dkim=pass; dmarc=pass"
    for k, v in entetes.items():
        m[k.replace("_", "-")] = v
    m.set_content("ci-joint")
    m.add_attachment(csv_texte.encode(), maintype="text", subtype="csv", filename="positions.csv")
    return m.as_bytes()


def _depot(s3, ses, cle, contenu):
    s3.objets[cle] = contenu
    evt = {"Records": [{"s3": {"bucket": {"name": "b"}, "object": {"key": cle}}}]}
    return handler.handler(evt, None, s3=s3, ses=ses, bedrock=FauxBedrock())


@pytest.fixture
def env(monkeypatch):
    for k, v in {"BUCKET": "b", "MODEL_ID": "eu.test", "EXPEDITEURS": "titres@banque-b.fr,@banque-a.fr",
                 "EXPEDITEUR": "no-reply@exemple.fr", "DESTINATAIRES": "analyste@exemple.fr"}.items():
        monkeypatch.setenv(k, v)


def test_handler_completude_et_idempotence(env):
    s3, ses = FauxS3(), FauxSES()
    _depot(s3, ses, "depot/manuel/a.csv", A.encode())
    assert ses.envois == [] and "entrant/A/2026-10.csv" in s3.objets
    r = _depot(s3, ses, "depot/mail/m1", _mail(B))
    assert r["rapports"] == {"2026-09": 1, "2026-10": 1} and len(ses.envois) == 2
    assert "total partiel" in ses.envois[1]["Content"]["Raw"]["Data"].decode()
    assert json.loads(s3.objets["sortie/2026-10/faits.json"])["valeurs"]["total"] == 1260000
    _depot(s3, ses, "depot/mail/m2", _mail(B))
    assert len(ses.envois) == 2
    _depot(s3, ses, "depot/manuel/b.csv", B.replace("31/10/2026;B102;Bond;140000,00", "31/10/2026;B102;Bond;141000,00").encode())
    assert len(ses.envois) == 3 and "sortie/2026-10/reporting_2026-10_v2.xlsx" in s3.objets
    assert "version 2 (annule et remplace)" in ses.envois[2]["Content"]["Raw"]["Data"].decode()


@pytest.mark.parametrize("mail", [
    _mail(B, de="pirate@ailleurs.fr"),
    _mail(B, Auto_Submitted="auto-replied"),
    _mail(B, de="MAILER-DAEMON@amazonses.com"),
])
def test_handler_mails_ignores(env, mail):
    s3, ses = FauxS3(), FauxSES()
    _depot(s3, ses, "depot/mail/x", mail)
    assert not any(k.startswith("entrant/") for k in s3.objets)


def test_handler_mail_virus_rejete(env):
    s3, ses = FauxS3(), FauxSES()
    _depot(s3, ses, "depot/mail/x", _mail(B).replace(b"X-SES-Virus-Verdict: PASS", b"X-SES-Virus-Verdict: FAIL"))
    assert not any(k.startswith("entrant/") for k in s3.objets)


def test_handler_notification_ses_ignoree(env):
    s3, ses = FauxS3(), FauxSES()
    assert _depot(s3, ses, "depot/mail/AMAZON_SES_SETUP_NOTIFICATION", b"test")["mois_traites"] == []


def test_relance(env):
    s3, ses = FauxS3(), FauxSES()
    s3.objets["entrant/A/2026-11.csv"] = b"x"
    r = handler.handler({"action": "relance"}, None, s3=s3, ses=ses, bedrock=None, aujourdhui=date(2026, 12, 3))
    sujet = email.message_from_bytes(ses.envois[0]["Content"]["Raw"]["Data"], policy=policy.default)["Subject"]
    assert r == {"relance": "2026-11", "manquants": ["B"]} and "dépositaire B" in sujet
