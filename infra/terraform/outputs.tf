output "api_url" {
  description = "Cloud Run API origin; set this as the Cloudflare Pages API_ORIGIN binding."
  value       = google_cloud_run_v2_service.api.uri
}

output "data_bucket" {
  value = google_storage_bucket.data.name
}

output "control_bucket" {
  value = google_storage_bucket.control.name
}

output "artifact_registry_repository" {
  value = google_artifact_registry_repository.containers.repository_id
}

output "admin_job_name" {
  value = google_cloud_run_v2_job.admin.name
}

output "scheduled_job_name" {
  value = google_cloud_run_v2_job.scheduled.name
}
