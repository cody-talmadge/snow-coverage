locals {
  api_name       = "${var.name_prefix}-api"
  admin_job_name = "${var.name_prefix}-admin-publish"
  cron_job_name  = "${var.name_prefix}-scheduled-publish"
  bucket_prefix  = replace("${var.project_id}-${var.name_prefix}", "_", "-")
}

resource "google_project_service" "required" {
  for_each = toset([
    "artifactregistry.googleapis.com",
    "cloudscheduler.googleapis.com",
    "firestore.googleapis.com",
    "iam.googleapis.com",
    "run.googleapis.com",
    "secretmanager.googleapis.com",
    "storage.googleapis.com",
  ])

  project            = var.project_id
  service            = each.value
  disable_on_destroy = false
}

resource "google_artifact_registry_repository" "containers" {
  depends_on    = [google_project_service.required]
  location      = var.region
  repository_id = "${var.name_prefix}-containers"
  description   = "Container images for the snow coverage beta"
  format        = "DOCKER"
}

resource "google_storage_bucket" "data" {
  name                        = "${local.bucket_prefix}-data"
  location                    = var.region
  uniform_bucket_level_access = true
  public_access_prevention    = "enforced"
  force_destroy               = false

  versioning {
    enabled = true
  }

  lifecycle_rule {
    condition {
      age        = 30
      with_state = "ARCHIVED"
    }
    action { type = "Delete" }
  }
}

resource "google_storage_bucket" "control" {
  name                        = "${local.bucket_prefix}-control"
  location                    = var.region
  uniform_bucket_level_access = true
  public_access_prevention    = "enforced"
  force_destroy               = false

  versioning {
    enabled = true
  }

  lifecycle_rule {
    condition {
      age        = 30
      with_state = "ARCHIVED"
    }
    action { type = "Delete" }
  }
}

resource "google_secret_manager_secret" "admin_password" {
  secret_id = var.api_admin_password_secret_id
  replication {
    auto {}
  }
}

resource "google_secret_manager_secret" "session_secret" {
  secret_id = var.api_admin_session_secret_id
  replication {
    auto {}
  }
}

resource "google_service_account" "api" {
  account_id   = "${var.name_prefix}-api"
  display_name = "Snow coverage public API"
}

# Private Native mode database for field reports. Reports use their own
# collection and are never stored with public model publication objects.
resource "google_firestore_database" "condition_reports" {
  project                 = var.project_id
  name                    = "(default)"
  location_id             = var.firestore_location
  type                    = "FIRESTORE_NATIVE"
  deletion_policy         = "ABANDON"
  delete_protection_state = "DELETE_PROTECTION_ENABLED"
  depends_on              = [google_project_service.required]
}

resource "google_project_iam_member" "api_firestore_user" {
  project = var.project_id
  role    = "roles/datastore.user"
  member  = "serviceAccount:${google_service_account.api.email}"
}

resource "google_service_account" "worker" {
  account_id   = "${var.name_prefix}-worker"
  display_name = "Snow coverage pipeline jobs"
}

resource "google_service_account" "scheduler" {
  account_id   = "${var.name_prefix}-scheduler"
  display_name = "Snow coverage forecast scheduler"
}

resource "google_storage_bucket_iam_member" "api_data_reader" {
  bucket = google_storage_bucket.data.name
  role   = "roles/storage.objectViewer"
  member = "serviceAccount:${google_service_account.api.email}"
}

resource "google_storage_bucket_iam_member" "api_control_admin" {
  bucket = google_storage_bucket.control.name
  role   = "roles/storage.objectAdmin"
  member = "serviceAccount:${google_service_account.api.email}"
}

resource "google_storage_bucket_iam_member" "worker_data_admin" {
  bucket = google_storage_bucket.data.name
  role   = "roles/storage.objectAdmin"
  member = "serviceAccount:${google_service_account.worker.email}"
}

resource "google_storage_bucket_iam_member" "worker_control_admin" {
  bucket = google_storage_bucket.control.name
  role   = "roles/storage.objectAdmin"
  member = "serviceAccount:${google_service_account.worker.email}"
}

resource "google_secret_manager_secret_iam_member" "api_password_reader" {
  secret_id = google_secret_manager_secret.admin_password.secret_id
  role      = "roles/secretmanager.secretAccessor"
  member    = "serviceAccount:${google_service_account.api.email}"
}

resource "google_secret_manager_secret_iam_member" "api_session_reader" {
  secret_id = google_secret_manager_secret.session_secret.secret_id
  role      = "roles/secretmanager.secretAccessor"
  member    = "serviceAccount:${google_service_account.api.email}"
}

resource "google_cloud_run_v2_job" "admin" {
  depends_on = [google_project_service.required]
  name       = local.admin_job_name
  location   = var.region

  # Cloud Run records the tool that last updated the job. Match the API service.
  lifecycle {
    ignore_changes = [client, client_version]
  }

  template {
    task_count  = 1
    parallelism = 1

    template {
      service_account       = google_service_account.worker.email
      timeout               = "3600s"
      max_retries           = 0
      execution_environment = "EXECUTION_ENVIRONMENT_GEN2"

      containers {
        image = var.worker_image
        resources {
          limits = { cpu = "2", memory = "8Gi" }
        }
        env {
          name  = "SNOW_MELT_JOB_KIND"
          value = "admin"
        }
        env {
          name  = "SNOW_MELT_REGION"
          value = var.snow_region
        }
        env {
          name  = "API_DATA_ROOT"
          value = "/tmp/snow-work"
        }
        env {
          name  = "SNOW_MELT_CONTROL_ROOT"
          value = "/mnt/snow-control"
        }
        env {
          name  = "SNOW_MELT_STATIC_ROOT"
          value = "/mnt/snow-data/processed/static"
        }
        env {
          name  = "SNOW_MELT_PUBLISH_MOUNT"
          value = "/mnt/snow-data"
        }
        env {
          name  = "SNOW_MELT_PUBLISH_MODE"
          value = "gcs"
        }
        env {
          name  = "SNOW_MELT_GCS_DATA_BUCKET"
          value = google_storage_bucket.data.name
        }
        env {
          name  = "SNOW_MELT_GCS_CONTROL_BUCKET"
          value = google_storage_bucket.control.name
        }
        env {
          name  = "SNOW_MELT_NWS_USER_AGENT"
          value = var.nws_user_agent
        }

        volume_mounts {
          name       = "scratch"
          mount_path = "/tmp/snow-work"
        }
        volume_mounts {
          name       = "data"
          mount_path = "/mnt/snow-data"
        }
        volume_mounts {
          name       = "control"
          mount_path = "/mnt/snow-control"
        }
      }

      volumes {
        name = "scratch"
        empty_dir {
          medium     = "DISK"
          size_limit = "10Gi"
        }
      }
      volumes {
        name = "data"
        gcs {
          bucket    = google_storage_bucket.data.name
          read_only = true
        }
      }
      volumes {
        name = "control"
        gcs {
          bucket = google_storage_bucket.control.name
        }
      }
    }
  }
}

resource "google_cloud_run_v2_job" "scheduled" {
  depends_on = [google_project_service.required]
  name       = local.cron_job_name
  location   = var.region

  # Cloud Run records the tool that last updated the job. Match the API service.
  lifecycle {
    ignore_changes = [client, client_version]
  }

  template {
    task_count  = 1
    parallelism = 1

    template {
      service_account       = google_service_account.worker.email
      timeout               = "3600s"
      max_retries           = 0
      execution_environment = "EXECUTION_ENVIRONMENT_GEN2"

      containers {
        image = var.worker_image
        resources {
          limits = { cpu = "2", memory = "8Gi" }
        }
        env {
          name  = "SNOW_MELT_JOB_KIND"
          value = "scheduled"
        }
        env {
          name  = "SNOW_MELT_REGION"
          value = var.snow_region
        }
        env {
          name  = "API_DATA_ROOT"
          value = "/tmp/snow-work"
        }
        env {
          name  = "SNOW_MELT_CONTROL_ROOT"
          value = "/mnt/snow-control"
        }
        env {
          name  = "SNOW_MELT_STATIC_ROOT"
          value = "/mnt/snow-data/processed/static"
        }
        env {
          name  = "SNOW_MELT_PUBLISH_MOUNT"
          value = "/mnt/snow-data"
        }
        env {
          name  = "SNOW_MELT_PUBLISH_MODE"
          value = "gcs"
        }
        env {
          name  = "SNOW_MELT_GCS_DATA_BUCKET"
          value = google_storage_bucket.data.name
        }
        env {
          name  = "SNOW_MELT_GCS_CONTROL_BUCKET"
          value = google_storage_bucket.control.name
        }
        env {
          name  = "SNOW_MELT_NWS_USER_AGENT"
          value = var.nws_user_agent
        }

        volume_mounts {
          name       = "scratch"
          mount_path = "/tmp/snow-work"
        }
        volume_mounts {
          name       = "data"
          mount_path = "/mnt/snow-data"
        }
        volume_mounts {
          name       = "control"
          mount_path = "/mnt/snow-control"
        }
      }

      volumes {
        name = "scratch"
        empty_dir {
          medium     = "DISK"
          size_limit = "10Gi"
        }
      }
      volumes {
        name = "data"
        gcs {
          bucket    = google_storage_bucket.data.name
          read_only = true
        }
      }
      volumes {
        name = "control"
        gcs {
          bucket = google_storage_bucket.control.name
        }
      }
    }
  }
}

resource "google_cloud_run_v2_service" "api" {
  depends_on = [
    google_project_service.required,
    google_storage_bucket_iam_member.api_data_reader,
    google_storage_bucket_iam_member.api_control_admin,
    google_project_iam_member.api_firestore_user,
    google_firestore_database.condition_reports,
    google_secret_manager_secret_iam_member.api_password_reader,
    google_secret_manager_secret_iam_member.api_session_reader,
    google_cloud_run_v2_job_iam_member.api_invokes_admin,
  ]
  name     = local.api_name
  location = var.region
  ingress  = "INGRESS_TRAFFIC_ALL"

  # Cloud Run populates these from the client that last updated the service.
  # They are informational metadata, not application configuration.
  lifecycle {
    ignore_changes = [client, client_version]
  }

  template {
    execution_environment = "EXECUTION_ENVIRONMENT_GEN2"
    service_account       = google_service_account.api.email
    scaling {
      min_instance_count = var.api_min_instances
      max_instance_count = var.api_max_instances
    }

    containers {
      image = var.api_image
      ports { container_port = 8080 }
      resources {
        limits = { cpu = "2", memory = "2Gi" }
      }
      env {
        name  = "API_ENV"
        value = "production"
      }
      env {
        name  = "SNOW_MELT_REGION"
        value = var.snow_region
      }
      env {
        name  = "CONDITION_REPORTS_BACKEND"
        value = "firestore"
      }
      env {
        name  = "GOOGLE_CLOUD_PROJECT"
        value = var.project_id
      }
      env {
        name  = "API_DATA_ROOT"
        value = "/mnt/snow-data"
      }
      env {
        name  = "API_CONTROL_ROOT"
        value = "/mnt/snow-control"
      }
      env {
        name  = "SNOW_MELT_JOB_MODE"
        value = "cloud_run"
      }
      env {
        name  = "CLOUD_RUN_PROJECT"
        value = var.project_id
      }
      env {
        name  = "CLOUD_RUN_REGION"
        value = var.region
      }
      env {
        name  = "SNOW_MELT_ADMIN_JOB_NAME"
        value = google_cloud_run_v2_job.admin.name
      }
      env {
        name  = "SNOW_MELT_GCS_DATA_BUCKET"
        value = google_storage_bucket.data.name
      }
      env {
        name  = "SNOW_MELT_GCS_CONTROL_BUCKET"
        value = google_storage_bucket.control.name
      }
      env {
        name  = "API_ALLOWED_ORIGINS"
        value = var.frontend_origin
      }
      env {
        name  = "API_ALLOWED_ORIGIN_REGEX"
        value = "^$"
      }
      env {
        name  = "API_ADMIN_ALLOWLIST"
        value = var.admin_allowlist
      }
      env {
        name  = "CF_ACCESS_TEAM_DOMAIN"
        value = var.cloudflare_access_team_domain
      }
      env {
        name  = "CF_ACCESS_AUDIENCE"
        value = var.cloudflare_access_audience
      }
      env {
        name  = "API_ADMIN_COOKIE_SECURE"
        value = "true"
      }
      env {
        name  = "SNOW_MELT_NWS_USER_AGENT"
        value = var.nws_user_agent
      }
      env {
        name = "API_ADMIN_PASSWORD"
        value_source {
          secret_key_ref {
            secret  = google_secret_manager_secret.admin_password.secret_id
            version = "latest"
          }
        }
      }
      env {
        name = "API_ADMIN_SESSION_SECRET"
        value_source {
          secret_key_ref {
            secret  = google_secret_manager_secret.session_secret.secret_id
            version = "latest"
          }
        }
      }
      volume_mounts {
        name       = "data"
        mount_path = "/mnt/snow-data"
      }
      volume_mounts {
        name       = "control"
        mount_path = "/mnt/snow-control"
      }
    }

    volumes {
      name = "data"
      gcs {
        bucket    = google_storage_bucket.data.name
        read_only = true
      }
    }
    volumes {
      name = "control"
      gcs {
        bucket = google_storage_bucket.control.name
      }
    }
  }
}

resource "google_cloud_run_v2_service_iam_member" "public_api" {
  name     = google_cloud_run_v2_service.api.name
  location = google_cloud_run_v2_service.api.location
  role     = "roles/run.invoker"
  member   = "allUsers"
}

resource "google_cloud_run_v2_job_iam_member" "api_invokes_admin" {
  name     = google_cloud_run_v2_job.admin.name
  location = google_cloud_run_v2_job.admin.location
  role     = "roles/run.invoker"
  member   = "serviceAccount:${google_service_account.api.email}"
}

resource "google_cloud_run_v2_job_iam_member" "scheduler_invokes_job" {
  name     = google_cloud_run_v2_job.scheduled.name
  location = google_cloud_run_v2_job.scheduled.location
  role     = "roles/run.invoker"
  member   = "serviceAccount:${google_service_account.scheduler.email}"
}

resource "google_service_account_iam_member" "scheduler_can_mint_token" {
  service_account_id = google_service_account.scheduler.name
  role               = "roles/iam.serviceAccountUser"
  member             = "serviceAccount:${google_project_service_identity.scheduler.email}"
}

resource "google_project_service_identity" "scheduler" {
  depends_on = [google_project_service.required]
  provider   = google-beta
  project    = var.project_id
  service    = "cloudscheduler.googleapis.com"
}

# Cloud Scheduler IAM is project-scoped, so keep this custom role to the one
# permission the deployment service account needs to update jobs in the project.
resource "google_project_iam_custom_role" "deployer_scheduler_job_updater" {
  depends_on  = [google_project_service.required]
  project     = var.project_id
  role_id     = "snowMeltSchedulerJobUpdater"
  title       = "Snow Melt Scheduler Job Updater"
  description = "Allows the backend deploy service account to update Cloud Scheduler jobs project-wide."
  permissions = ["cloudscheduler.jobs.update"]
  stage       = "GA"
}

resource "google_project_iam_member" "deployer_scheduler_job_updater" {
  project = var.project_id
  role    = google_project_iam_custom_role.deployer_scheduler_job_updater.name
  member  = "serviceAccount:${var.deployment_service_account_email}"
}

resource "google_service_account_iam_member" "deployer_can_act_as_scheduler" {
  service_account_id = google_service_account.scheduler.name
  role               = "roles/iam.serviceAccountUser"
  member             = "serviceAccount:${var.deployment_service_account_email}"
}

resource "google_cloud_scheduler_job" "publish" {
  depends_on = [
    google_project_service.required,
    google_cloud_run_v2_job_iam_member.scheduler_invokes_job,
    google_service_account_iam_member.scheduler_can_mint_token,
    google_project_iam_member.deployer_scheduler_job_updater,
    google_service_account_iam_member.deployer_can_act_as_scheduler,
  ]
  name      = "${var.name_prefix}-publish-12h"
  region    = var.region
  schedule  = var.scheduler_cron
  time_zone = "Etc/UTC"

  http_target {
    http_method = "POST"
    uri         = "https://run.googleapis.com/v2/${google_cloud_run_v2_job.scheduled.id}:run"
    oauth_token {
      service_account_email = google_service_account.scheduler.email
      scope                 = "https://www.googleapis.com/auth/cloud-platform"
    }
  }
}
