terraform {
  required_version = ">= 1.10"
  backend "s3" {
    key          = "reporting-portefeuille/terraform.tfstate"
    region       = "eu-west-3"
    encrypt      = true
    use_lockfile = true
  }
  required_providers {
    aws = {
      source  = "hashicorp/aws"
      version = "~> 6.0"
    }
    archive = {
      source  = "hashicorp/archive"
      version = "~> 2.7"
    }
  }
}

provider "aws" {
  region = "eu-west-3"
}

data "aws_caller_identity" "moi" {}

locals {
  compte      = data.aws_caller_identity.moi.account_id
  region      = "eu-west-3"
  domaine     = var.domaine != ""
  expediteur  = var.expediteur != "" ? var.expediteur : "no-reply@${var.domaine}"
  adresses    = toset(concat(var.destinataires, local.domaine ? [] : [local.expediteur]))
  regle_ses   = "arn:aws:ses:${local.region}:${local.compte}:receipt-rule-set/${var.nom}:receipt-rule/depot-mail"
  modele_base = replace(var.model_id, "/^(eu|us|apac|au|jp|ca|global)[.]/", "")
  modeles     = startswith(var.model_id, "global.") ? ["*", ""] : var.bedrock_regions
}

# --- Stockage -----------------------------------------------------------------

resource "aws_s3_bucket" "donnees" {
  bucket_prefix = "${var.nom}-"
}

resource "aws_s3_bucket_public_access_block" "donnees" {
  bucket                  = aws_s3_bucket.donnees.id
  block_public_acls       = true
  block_public_policy     = true
  ignore_public_acls      = true
  restrict_public_buckets = true
}

resource "aws_s3_bucket_server_side_encryption_configuration" "donnees" {
  bucket = aws_s3_bucket.donnees.id
  rule {
    apply_server_side_encryption_by_default {
      sse_algorithm = "AES256"
    }
  }
}

resource "aws_s3_bucket_versioning" "donnees" {
  bucket = aws_s3_bucket.donnees.id
  versioning_configuration {
    status = "Enabled"
  }
}

resource "aws_s3_bucket_lifecycle_configuration" "donnees" {
  bucket = aws_s3_bucket.donnees.id
  dynamic "rule" {
    for_each = toset(["depot/", "entrant/", "sortie/"])
    content {
      id     = "retention-${trimsuffix(rule.value, "/")}"
      status = "Enabled"
      filter {
        prefix = rule.value
      }
      expiration {
        days = var.retention_jours
      }
      noncurrent_version_expiration {
        noncurrent_days = var.retention_jours
      }
    }
  }
  depends_on = [aws_s3_bucket_versioning.donnees]
}

data "aws_iam_policy_document" "bucket" {
  dynamic "statement" {
    for_each = local.domaine ? [1] : []
    content {
      sid       = "SESDepotMail"
      actions   = ["s3:PutObject"]
      resources = ["${aws_s3_bucket.donnees.arn}/depot/mail/*"]
      principals {
        type        = "Service"
        identifiers = ["ses.amazonaws.com"]
      }
      condition {
        test     = "StringEquals"
        variable = "aws:SourceAccount"
        values   = [local.compte]
      }
      condition {
        test     = "ArnLike"
        variable = "aws:SourceArn"
        values   = [local.regle_ses]
      }
    }
  }
  statement {
    sid       = "TLSUniquement"
    effect    = "Deny"
    actions   = ["s3:*"]
    resources = [aws_s3_bucket.donnees.arn, "${aws_s3_bucket.donnees.arn}/*"]
    principals {
      type        = "*"
      identifiers = ["*"]
    }
    condition {
      test     = "Bool"
      variable = "aws:SecureTransport"
      values   = ["false"]
    }
  }
}

resource "aws_s3_bucket_policy" "donnees" {
  bucket     = aws_s3_bucket.donnees.id
  policy     = data.aws_iam_policy_document.bucket.json
  depends_on = [aws_s3_bucket_public_access_block.donnees]
}

resource "aws_s3_object" "config" {
  for_each = {
    "config/depositaires.json" = "${path.module}/../config/depositaires.json"
    "config/taux.csv"          = "${path.module}/../config/taux.csv"
    "config/prompt.txt"        = "${path.module}/../prompt.txt"
  }
  bucket = aws_s3_bucket.donnees.id
  key    = each.key
  source = each.value
  etag   = filemd5(each.value)
}

resource "aws_s3_bucket_notification" "depot" {
  bucket = aws_s3_bucket.donnees.id
  lambda_function {
    lambda_function_arn = aws_lambda_function.reporting.arn
    events              = ["s3:ObjectCreated:*"]
    filter_prefix       = "depot/"
  }
  depends_on = [aws_lambda_permission.s3]
}

# --- SES ----------------------------------------------------------------------

resource "aws_sesv2_email_identity" "domaine" {
  count          = local.domaine ? 1 : 0
  email_identity = var.domaine
}

resource "aws_sesv2_email_identity" "adresses" {
  for_each       = local.adresses
  email_identity = each.value
}

resource "aws_ses_receipt_rule_set" "reporting" {
  count         = local.domaine ? 1 : 0
  rule_set_name = var.nom
}

resource "aws_ses_active_receipt_rule_set" "reporting" {
  count         = local.domaine ? 1 : 0
  rule_set_name = aws_ses_receipt_rule_set.reporting[0].rule_set_name
}

resource "aws_ses_receipt_rule" "depot_mail" {
  count         = local.domaine ? 1 : 0
  name          = "depot-mail"
  rule_set_name = aws_ses_receipt_rule_set.reporting[0].rule_set_name
  recipients    = ["reporting@${var.domaine}"]
  enabled       = true
  scan_enabled  = true
  tls_policy    = "Require"
  s3_action {
    bucket_name       = aws_s3_bucket.donnees.id
    object_key_prefix = "depot/mail/"
    position          = 1
  }
  depends_on = [aws_s3_bucket_policy.donnees]
}

# --- Lambda -------------------------------------------------------------------

data "archive_file" "lambda" {
  type        = "zip"
  source_dir  = "${path.module}/../build"
  output_path = "${path.module}/lambda.zip"
}

resource "aws_cloudwatch_log_group" "lambda" {
  name              = "/aws/lambda/${var.nom}"
  retention_in_days = 30
}

data "aws_iam_policy_document" "assume_lambda" {
  statement {
    actions = ["sts:AssumeRole"]
    principals {
      type        = "Service"
      identifiers = ["lambda.amazonaws.com"]
    }
  }
}

data "aws_iam_policy_document" "lambda" {
  statement {
    actions   = ["s3:GetObject"]
    resources = ["${aws_s3_bucket.donnees.arn}/depot/*", "${aws_s3_bucket.donnees.arn}/config/*"]
  }
  statement {
    actions   = ["s3:GetObject", "s3:PutObject"]
    resources = ["${aws_s3_bucket.donnees.arn}/entrant/*", "${aws_s3_bucket.donnees.arn}/sortie/*"]
  }
  statement {
    actions   = ["s3:ListBucket"]
    resources = [aws_s3_bucket.donnees.arn]
  }
  statement {
    actions = ["bedrock:InvokeModel"]
    resources = concat(
      ["arn:aws:bedrock:${local.region}:${local.compte}:inference-profile/${var.model_id}"],
      [for r in local.modeles : "arn:aws:bedrock:${r}::foundation-model/${local.modele_base}"]
    )
  }
  statement {
    actions = ["ses:SendEmail", "ses:SendRawEmail"]
    resources = concat(aws_sesv2_email_identity.domaine[*].arn,
    [for i in aws_sesv2_email_identity.adresses : i.arn])
  }
  statement {
    actions   = ["logs:CreateLogStream", "logs:PutLogEvents"]
    resources = ["${aws_cloudwatch_log_group.lambda.arn}:*"]
  }
}

resource "aws_iam_role" "lambda" {
  name               = "${var.nom}-lambda"
  assume_role_policy = data.aws_iam_policy_document.assume_lambda.json
}

resource "aws_iam_role_policy" "lambda" {
  role   = aws_iam_role.lambda.id
  policy = data.aws_iam_policy_document.lambda.json
}

resource "aws_lambda_function" "reporting" {
  function_name                  = var.nom
  role                           = aws_iam_role.lambda.arn
  runtime                        = "python3.13"
  architectures                  = ["arm64"]
  handler                        = "reporting.handler.handler"
  filename                       = data.archive_file.lambda.output_path
  source_code_hash               = data.archive_file.lambda.output_base64sha256
  memory_size                    = 256
  timeout                        = 180
  reserved_concurrent_executions = var.concurrence_reservee
  environment {
    variables = {
      BUCKET        = aws_s3_bucket.donnees.id
      MODEL_ID      = var.model_id
      EXPEDITEURS   = join(",", var.expediteurs)
      EXPEDITEUR    = local.expediteur
      DESTINATAIRES = join(",", var.destinataires)
    }
  }
  depends_on = [aws_cloudwatch_log_group.lambda, aws_iam_role_policy.lambda]
}

resource "aws_lambda_permission" "s3" {
  statement_id   = "depot-s3"
  action         = "lambda:InvokeFunction"
  function_name  = aws_lambda_function.reporting.function_name
  principal      = "s3.amazonaws.com"
  source_arn     = aws_s3_bucket.donnees.arn
  source_account = local.compte
}

# --- Relance quotidienne --------------------------------------------------------

data "aws_iam_policy_document" "assume_scheduler" {
  statement {
    actions = ["sts:AssumeRole"]
    principals {
      type        = "Service"
      identifiers = ["scheduler.amazonaws.com"]
    }
    condition {
      test     = "StringEquals"
      variable = "aws:SourceAccount"
      values   = [local.compte]
    }
  }
}

resource "aws_iam_role" "scheduler" {
  name               = "${var.nom}-scheduler"
  assume_role_policy = data.aws_iam_policy_document.assume_scheduler.json
}

resource "aws_iam_role_policy" "scheduler" {
  role = aws_iam_role.scheduler.id
  policy = jsonencode({
    Version   = "2012-10-17"
    Statement = [{ Effect = "Allow", Action = "lambda:InvokeFunction", Resource = aws_lambda_function.reporting.arn }]
  })
}

resource "aws_scheduler_schedule" "relance" {
  name                         = "${var.nom}-relance"
  schedule_expression          = "cron(0 8 ${var.fenetre_relance} * ? *)"
  schedule_expression_timezone = "Europe/Paris"
  flexible_time_window {
    mode = "OFF"
  }
  target {
    arn      = aws_lambda_function.reporting.arn
    role_arn = aws_iam_role.scheduler.arn
    input    = jsonencode({ action = "relance" })
  }
}

# --- Supervision ----------------------------------------------------------------

resource "aws_sns_topic" "alertes" {
  name = "${var.nom}-alertes"
}

resource "aws_sns_topic_subscription" "alertes" {
  topic_arn = aws_sns_topic.alertes.arn
  protocol  = "email"
  endpoint  = var.email_alertes
}

resource "aws_cloudwatch_metric_alarm" "erreurs" {
  alarm_name          = "${var.nom}-erreurs"
  namespace           = "AWS/Lambda"
  metric_name         = "Errors"
  dimensions          = { FunctionName = aws_lambda_function.reporting.function_name }
  statistic           = "Sum"
  period              = 300
  evaluation_periods  = 1
  threshold           = 0
  comparison_operator = "GreaterThanThreshold"
  treat_missing_data  = "notBreaching"
  alarm_actions       = [aws_sns_topic.alertes.arn]
}
