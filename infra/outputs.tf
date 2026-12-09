output "bucket" {
  value = aws_s3_bucket.donnees.id
}

output "enregistrements_dns" {
  description = "Enregistrements à créer chez le client pour le sous-domaine (vide sans domaine)."
  value = concat(
    local.domaine ? [
      { nom = var.domaine, type = "MX", valeur = "10 inbound-smtp.eu-west-3.amazonaws.com" },
      { nom = var.domaine, type = "TXT", valeur = "v=spf1 include:amazonses.com -all" },
      { nom = "_dmarc.${var.domaine}", type = "TXT", valeur = "v=DMARC1; p=quarantine; adkim=r; aspf=r" },
    ] : [],
    [for t in flatten(aws_sesv2_email_identity.domaine[*].dkim_signing_attributes[*].tokens) :
    { nom = "${t}._domainkey.${var.domaine}", type = "CNAME", valeur = "${t}.dkim.amazonses.com" }]
  )
}
