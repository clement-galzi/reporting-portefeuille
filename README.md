# Reporting mensuel de portefeuille

Les dépositaires envoient leurs CSV à `reporting@<domaine>`. SES dépose le mail dans S3, une Lambda vérifie l'expéditeur, découpe le fichier par mois, consolide, calcule, fait rédiger 3 phrases par Claude (Bedrock), les contrôle, puis envoie l'Excel à l'analyste.

```
reporting/  core.py (calculs, faits.json) · commentaire.py (LLM, contrôle, repli) · excel.py · handler.py (Lambda) · __main__.py
config/     depositaires.json (correspondances) · taux.csv          prompt.txt (prompt système)
infra/      main.tf · variables.tf · outputs.tf                   tests/  build.sh  bootstrap.sh  data/
.github/workflows/deploy.yml (CI)
```

## Prérequis
Python 3.13, `pip install XlsxWriter pytest`. Pour déployer : Terraform ≥ 1.10, AWS CLI, bash (Git Bash sous Windows).

## En local, sans compte AWS
```
python -m pytest -q
python -m reporting data/depositaire_a.csv data/depositaire_b.csv --out sortie/
```
Le résultat va dans `sortie/<AAAA-MM>/` (`reporting_<mois>.xlsx`, `faits.json`). `--llm simule` (par défaut) rejoue l'exemple validé : il passe le contrôle pour 2026-10. Pour 2026-09 il est rejeté, et c'est le commentaire modèle généré par le code qui prend le relais, marqué comme tel. `--llm bedrock` appelle Bedrock avec `MODEL_ID` et vos identifiants AWS.

## Déploiement
1. **Modèle** : activez l'accès au modèle Claude dans la console Bedrock (formulaire Anthropic à la première utilisation), puis récupérez l'identifiant du profil UE courant et ses régions de destination :
   `aws bedrock list-inference-profiles --region eu-west-3 --query "inferenceProfileSummaries[?starts_with(inferenceProfileId,'eu.anthropic')].inferenceProfileId"`
   `aws bedrock get-inference-profile --region eu-west-3 --inference-profile-identifier <id> --query "models[].modelArn"`
2. `./build.sh` : copie `reporting/` et installe XlsxWriter dans `build/`, que Terraform zippe.
3. Déploiement par la CI (voir ci-dessous), ou à la main dans `infra/` : créez un `terraform.tfvars` (`destinataires`, `email_alertes`, `model_id`, puis `domaine` et `expediteurs`, ou bien `expediteur`, et `bedrock_regions` si la liste diffère), puis `terraform init -backend-config="bucket=<TF_STATE_BUCKET>" && terraform apply`.
4. Avec un domaine, transmettez à l'IT la sortie `terraform output enregistrements_dns`. Les adresses vérifiées par SES et l'abonné SNS doivent cliquer sur le lien de vérification reçu.

**Sans domaine** (`domaine` vide) : aucune réception SES n'est créée. Les CSV se déposent à la main avec `aws s3 cp fichier.csv s3://<bucket>/depot/manuel/` et le traitement est identique. Les rapports partent de `expediteur`, une adresse que vous possédez, vérifiée par SES. Depuis une adresse Gmail ou Outlook, ils risquent d'arriver en spam.

L'état Terraform est dans un bucket S3 dédié (`backend "s3"`, verrou `use_lockfile`), partagé par la CI et le poste local.

## CI GitHub Actions (`.github/workflows/deploy.yml`)
Chaque push et chaque pull request lancent les tests pytest, `terraform fmt -check` et `validate`. Un push sur `main` lance en plus `build.sh` puis `terraform apply`, avec une connexion OIDC, sans clé AWS stockée.

Mise en place, une seule fois :
1. Avec un profil AWS administrateur, lancez `./bootstrap.sh`. Il crée le bucket d'état, le fournisseur OIDC GitHub et le rôle `github-deploiement-reporting-portefeuille`. Ce rôle ne peut être assumé que depuis la branche `main` de ce dépôt, et ses droits sont limités aux ressources `reporting-portefeuille-*`.
2. Créez les **variables** GitHub `MODEL_ID` (par exemple `eu.anthropic.claude-haiku-5-5`), et `DOMAINE` si vous en avez un.
3. Créez les **secrets** GitHub `AWS_ROLE_ARN` et `TF_STATE_BUCKET` (affichés par le script), `DESTINATAIRES` (liste JSON, par exemple `["analyste@exemple.fr"]`) et `EMAIL_ALERTES`. Ajoutez `EXPEDITEUR` sans domaine, ou `EXPEDITEURS` avec un domaine (liste JSON, par exemple `["titres@banque-b.fr","@banque-a.fr"]`).

Le dépôt étant public, la sortie de `terraform apply` est masquée dans les logs : consultez le plan en local si besoin.

Dépôt manuel possible : `aws s3 cp fichier.csv s3://<bucket>/depot/manuel/`.

## Enregistrements DNS à donner à l'IT (sous-domaine dédié)
| Nom | Type | Valeur |
|---|---|---|
| `<domaine>` | MX | `10 inbound-smtp.eu-west-3.amazonaws.com` |
| `<jeton>._domainkey.<domaine>` (×3) | CNAME | `<jeton>.dkim.amazonses.com` |
| `<domaine>` | TXT (conseillé) | `v=spf1 include:amazonses.com -all` |
| `_dmarc.<domaine>` | TXT (conseillé) | `v=DMARC1; p=quarantine; adkim=r; aspf=r` |

## Coût attendu
Moins de 1 € par mois. Les postes sont l'alarme CloudWatch (0,10 $), une dizaine d'appels Bedrock d'environ 3 000 jetons (quelques centimes), et la réception et l'envoi SES (quelques centimes). S3, Lambda, Scheduler et SNS restent dans les paliers gratuits ou à quelques centimes.

## Choix de simplicité
- La relance quotidienne prévient les analystes internes, pas les banques, car SES reste en bac à sable.
- Un mail n'est accepté que si l'expéditeur est sur la liste blanche, avec antivirus et antispam SES à `PASS`, `dmarc=pass`, et SPF ou DKIM à `pass` (DMARC exige déjà l'un des deux, aligné).
- Le prompt est stocké dans `config/prompt.txt` sur S3, pour qu'une seule permission `config/*` suffise.
- L'empreinte d'idempotence couvre les lignes normalisées par (dépositaire, mois) et les taux des deux mois comparés.
- `s3:ListBucket` est accordé sur le bucket : sans lui, S3 renvoie 403 au lieu de 404 pour un fichier absent.
- La Lambda tourne en arm64 (moins chère). Il n'y a pas de `__init__.py` : `reporting/` est un paquet implicite.
- Le modèle déployé est Amazon Ergo-1.0 (`MODEL_ID = global.amazon.ergo-1.0`), car ce compte n'a pas accès aux modèles Claude. Ergo n'a pas de profil UE : avec le profil mondial, `faits.json` (agrégats et lignes en alerte) peut être traité hors de l'UE. Pour revenir en UE, remettez un profil `eu.` : Terraform ajuste les droits IAM selon le préfixe.
- Le timeout de la Lambda est de 180 s, et non 60 s, car un modèle à raisonnement peut répondre lentement.

## Limites connues
- **Un seul jeu de règles de réception SES actif par région et par compte** : `apply` remplace celui qui existe peut-être déjà en eu-west-3.
- `reserved_concurrent_executions = 1` échoue sur un compte dont le quota de concurrence est de 10, le minimum non réservé. Dans ce cas, demandez une hausse du quota ou mettez la variable GitHub `CONCURRENCE_RESERVEE` à `-1` (deux dépôts simultanés pourraient alors produire un rapport en double).
- Bac à sable SES : envoi uniquement vers des adresses vérifiées, 200 mails par jour.
- Les taux ne se mettent à jour que par `terraform apply` après modification de `config/taux.csv`. Le rapport est régénéré au dépôt suivant d'un fichier.
- CSV en UTF-8 ou Latin-1, dates `AAAA-MM-JJ` ou `JJ/MM/AAAA`, virgule ou point décimal. Une ligne en double n'est détectée qu'au sein d'un même fichier.
- Le « mois en cours de clôture » de la relance est le mois précédant la date du jour (UTC).
- Le rôle de déploiement peut créer des rôles IAM `reporting-portefeuille-*` avec n'importe quelles permissions. Quiconque peut pousser sur `main` peut donc obtenir des droits étendus dans le compte. Il faut protéger la branche `main`, et ajouter une *permissions boundary* si le compte est partagé.
- Les CSV de `data/` ont été construits pour reproduire exactement les chiffres attendus : le dépôt d'origine ne les contenait pas.
