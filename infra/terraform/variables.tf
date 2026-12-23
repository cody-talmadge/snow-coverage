variable "project_id" {
  description = "Existing GCP project with billing enabled."
  type        = string
}

variable "region" {
  description = "Cloud Run and regional bucket location."
  type        = string
  default     = "us-west1"
}

variable "snow_region" {
  description = "Snow model region id. Production defaults to the PNW region."
  type        = string
  default     = "pnw"
  validation {
    condition     = contains(["mt_hood", "pnw"], var.snow_region)
    error_message = "snow_region must be mt_hood or pnw."
  }
}

variable "firestore_location" {
  description = "Firestore database location; must be selected before first apply because it cannot be changed later."
  type        = string
  default     = "us-west1"
}

variable "name_prefix" {
  description = "Short unique prefix for beta resources."
  type        = string
  default     = "snow-melt"
}

variable "api_image" {
  description = "Immutable Artifact Registry image URL for apps/api/Dockerfile."
  type        = string
}

variable "worker_image" {
  description = "Immutable Artifact Registry image URL for apps/pipeline/Dockerfile."
  type        = string
}

variable "deployment_service_account_email" {
  description = "Email for the GitHub Actions service account that deploys backend images."
  type        = string
}

variable "nws_user_agent" {
  description = "Application contact string used when calling the National Weather Service API."
  type        = string
}

variable "admin_allowlist" {
  description = "Comma-separated email addresses permitted to use the admin console after Cloudflare Access."
  type        = string
}

variable "cloudflare_access_team_domain" {
  description = "Cloudflare Zero Trust team domain, for example https://team.cloudflareaccess.com."
  type        = string
}

variable "cloudflare_access_audience" {
  description = "Cloudflare Access application audience tag for the protected admin app."
  type        = string
}

variable "frontend_origin" {
  description = "Exact public Pages/custom-domain origin, with no trailing slash."
  type        = string
}

variable "scheduler_cron" {
  description = "UTC schedule for weather and snow forecast refreshes."
  type        = string
  default     = "0 1-23/2 * * *"
}

variable "api_min_instances" {
  description = "Keep at zero for a low-cost beta; cold starts are expected."
  type        = number
  default     = 0
}

variable "api_max_instances" {
  description = "Keep one API instance in the beta while config writes use the process lock."
  type        = number
  default     = 1
}

variable "api_admin_password_secret_id" {
  description = "Existing Secret Manager secret ID containing the admin password."
  type        = string
  default     = "snow-melt-admin-password"
}

variable "api_admin_session_secret_id" {
  description = "Existing Secret Manager secret ID containing the cookie signing secret."
  type        = string
  default     = "snow-melt-admin-session-secret"
}
