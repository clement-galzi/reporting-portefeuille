variable "nom" {
  description = "Préfixe des ressources."
  type        = string
  default     = "reporting-portefeuille"
}

variable "domaine" {
  description = "Sous-domaine dédié à la réception et à l'envoi (ex. reporting.assureur.fr)."
  type        = string
}

variable "expediteurs" {
  description = "Liste blanche des expéditeurs dépositaires : adresses exactes ou domaines préfixés par @."
  type        = list(string)
}

variable "destinataires" {
  description = "Adresses internes des analystes (vérifiées dans SES, bac à sable)."
  type        = list(string)
}

variable "email_alertes" {
  description = "Adresse abonnée au topic SNS des alarmes."
  type        = string
}

variable "model_id" {
  description = "Identifiant du profil d'inférence UE Bedrock (ex. eu.anthropic.claude-...)."
  type        = string
}

variable "bedrock_regions" {
  description = "Régions de destination du profil d'inférence UE."
  type        = list(string)
  default     = ["eu-central-1", "eu-north-1", "eu-south-1", "eu-south-2", "eu-west-1", "eu-west-3"]
}

variable "retention_jours" {
  description = "Durée de conservation des fichiers déposés, entrants et produits."
  type        = number
  default     = 3650
}

variable "fenetre_relance" {
  description = "Jours du mois où la relance quotidienne de 8 h (Europe/Paris) est active."
  type        = string
  default     = "1-10"
}
