#!/usr/bin/env bash
# À lancer une seule fois, avec un profil AWS administrateur : crée le bucket d'état Terraform,
# le fournisseur OIDC GitHub et le rôle que la CI assume pour déployer.
set -euo pipefail
REPO="${REPO:-clement-galzi/reporting-portefeuille}"
# Format « sujet immuable » de GitHub (gh api repos/<repo>/actions/oidc/customization/sub)
REPO_IMMUABLE="${REPO_IMMUABLE:-clement-galzi@47100370/reporting-portefeuille@1489576394}"
NOM=reporting-portefeuille
REGION=eu-west-3
COMPTE=$(aws sts get-caller-identity --query Account --output text)
ETAT="tfstate-$NOM-$COMPTE"
ROLE="github-deploiement-$NOM"
OIDC="arn:aws:iam::$COMPTE:oidc-provider/token.actions.githubusercontent.com"

if ! aws s3api head-bucket --bucket "$ETAT" 2>/dev/null; then
  aws s3api create-bucket --bucket "$ETAT" --region "$REGION" --create-bucket-configuration LocationConstraint="$REGION"
fi
aws s3api put-public-access-block --bucket "$ETAT" --public-access-block-configuration \
  BlockPublicAcls=true,IgnorePublicAcls=true,BlockPublicPolicy=true,RestrictPublicBuckets=true
aws s3api put-bucket-versioning --bucket "$ETAT" --versioning-configuration Status=Enabled

aws iam get-open-id-connect-provider --open-id-connect-provider-arn "$OIDC" >/dev/null 2>&1 ||
  aws iam create-open-id-connect-provider --url https://token.actions.githubusercontent.com --client-id-list sts.amazonaws.com

CONFIANCE=$(cat <<EOF
{"Version": "2012-10-17", "Statement": [{"Effect": "Allow", "Principal": {"Federated": "$OIDC"},
  "Action": "sts:AssumeRoleWithWebIdentity",
  "Condition": {"StringEquals": {"token.actions.githubusercontent.com:aud": "sts.amazonaws.com",
                                 "token.actions.githubusercontent.com:sub": ["repo:$REPO:ref:refs/heads/main",
                                                                             "repo:$REPO_IMMUABLE:ref:refs/heads/main"]}}}]}
EOF
)
DROITS=$(cat <<EOF
{"Version": "2012-10-17", "Statement": [
  {"Effect": "Allow", "Action": ["s3:ListBucket", "s3:GetObject", "s3:PutObject", "s3:DeleteObject"],
   "Resource": ["arn:aws:s3:::$ETAT", "arn:aws:s3:::$ETAT/*"]},
  {"Effect": "Allow", "Action": "s3:*", "Resource": ["arn:aws:s3:::$NOM-*"]},
  {"Effect": "Allow", "Action": "lambda:*", "Resource": "arn:aws:lambda:$REGION:$COMPTE:function:$NOM"},
  {"Effect": "Allow", "Action": "iam:*", "Resource": "arn:aws:iam::$COMPTE:role/$NOM-*"},
  {"Effect": "Allow", "Action": "sns:*", "Resource": "arn:aws:sns:$REGION:$COMPTE:$NOM-*"},
  {"Effect": "Allow", "Action": "scheduler:*", "Resource": "arn:aws:scheduler:$REGION:$COMPTE:schedule/default/$NOM-*"},
  {"Effect": "Allow", "Action": ["ses:*", "logs:*", "cloudwatch:*"], "Resource": "*"}]}
EOF
)
aws iam get-role --role-name "$ROLE" >/dev/null 2>&1 ||
  aws iam create-role --role-name "$ROLE" --assume-role-policy-document "$CONFIANCE" >/dev/null
aws iam update-assume-role-policy --role-name "$ROLE" --policy-document "$CONFIANCE"
aws iam put-role-policy --role-name "$ROLE" --policy-name deploiement --policy-document "$DROITS"

echo "Variables GitHub à créer :"
echo "  AWS_ROLE_ARN    = arn:aws:iam::$COMPTE:role/$ROLE"
echo "  TF_STATE_BUCKET = $ETAT"
