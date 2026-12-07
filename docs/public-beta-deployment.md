# Public beta deployment

This runbook deploys the Mt. Hood pilot as a small public beta. It uses Cloudflare Pages for the static React UI and same-origin API proxy, Cloud Run for the API and two pipeline jobs, Cloud Storage for private data/control files, and Cloud Scheduler for the daily SNODAS refresh and retries. Terraform manages the GCP resources. Cloudflare Pages and Access are configured in Cloudflare because they are outside the Google provider here.

The snow model and forecast are experimental. This is a deployment path, not a scientific validation sign-off. The public app must retain that qualification and show data freshness. The first release is Mt. Hood, Oregon; it does not default to California because this repository only has Mt. Hood inputs and region configuration.

## Before starting

- Choose a GCP project with billing enabled. `us-west1` is the default so compute and buckets stay in Oregon.
- Install and authenticate `gcloud`, Docker, and Terraform 1.6 or newer. Use a user or CI identity that can enable APIs, create IAM bindings, buckets, service accounts, Cloud Run resources, Scheduler resources, and Secret Manager resources.
- Create a Cloudflare account/project for Pages. Pick the permanent public origin now (the `*.pages.dev` origin or a custom domain) and set it as `frontend_origin`.
- Create a Cloudflare Access self-hosted application for the admin route (`/` is acceptable for a single-user beta if the whole site should be private; otherwise use a path rule that protects admin usage). Restrict identities to the owner. Copy its team domain and audience tag.
- Provide the National Weather Service user-agent contact string. The worker must identify itself when requesting NWS data.
- Confirm current GCP budget alerts and billing notifications in the Cloud Console. A small beta can still incur egress, Cloud Run, Cloud Storage, and Artifact Registry charges; the project budget should be configured before public traffic.

## 1. Prepare static data and Terraform state

Terraform's remote state bucket must exist before `terraform init`. Create a dedicated private bucket with uniform access and versioning in the selected project; do not use the application's data or control bucket for state. Example:

```sh
gcloud config set project YOUR_PROJECT_ID
gcloud services enable storage.googleapis.com
gcloud storage buckets create gs://YOUR_UNIQUE_TF_STATE_BUCKET --location=us-west1 --uniform-bucket-level-access
gcloud storage buckets update gs://YOUR_UNIQUE_TF_STATE_BUCKET --versioning
```

Run the existing static ingestion and terrain derivation locally, review the generated manifest and outputs, then upload them to the data bucket after Terraform creates it:

```sh
pnpm data:static
pnpm data:terrain
```

These static inputs are intentionally not in the twice-daily pipeline. Canopy, elevation, aspect, and derived terrain layers should only be regenerated when the upstream source, region grid, or processing code changes.

## 2. Bootstrap the GCP resources and secrets

Copy `infra/terraform/terraform.tfvars.example` to `infra/terraform/terraform.tfvars`, fill the project ID, deployment service account email, NWS contact, Cloudflare Access values, exact frontend origin, and image tags. Do not commit the filled tfvars file. Configure the state backend with the bucket created above by adding a `backend "gcs"` block to a local-only backend file or by running `terraform init -backend-config="bucket=..."`; keep the bucket name out of shared state configuration if it is private infrastructure metadata.

Initialize and apply the resource foundation first (repository, buckets, service accounts, IAM, and Secret Manager secret containers). The deployment service account needs permission to update Cloud Scheduler jobs and to attach the scheduler service account when Terraform updates the job. Cloud Scheduler IAM is project-scoped, so Terraform creates a custom role containing only `cloudscheduler.jobs.update` and binds it to the deployment service account. It also grants `roles/iam.serviceAccountUser` on only the scheduler service account. A project IAM administrator must bootstrap these grants once; the GitHub deployer intentionally cannot create project roles or IAM bindings. Since the Cloud Run resources need pushed image tags and secret versions, first apply only the foundations as a project IAM administrator:

```sh
cd infra/terraform
terraform init -backend-config="bucket=YOUR_UNIQUE_TF_STATE_BUCKET"
terraform apply -target=google_project_service.required \
  -target=google_artifact_registry_repository.containers \
  -target=google_storage_bucket.data -target=google_storage_bucket.control \
  -target=google_secret_manager_secret.admin_password \
  -target=google_secret_manager_secret.session_secret \
  -target=google_service_account.api -target=google_service_account.worker \
  -target=google_service_account.scheduler \
  -target=google_project_iam_custom_role.deployer_scheduler_job_updater \
  -target=google_project_iam_member.deployer_scheduler_job_updater \
  -target=google_service_account_iam_member.deployer_can_act_as_scheduler
```

The custom role grant applies across the project because Cloud Scheduler does not support per-job IAM. Its single permission lets the deployer update any Cloud Scheduler job in the project; keep this project limited to trusted jobs and review this scope before applying. The `roles/iam.serviceAccountUser` grant is scoped to the scheduler service account. The normal backend workflow continues to reject IAM changes. After an administrator has applied all three grants into the shared Terraform state, the workflow can update the scheduler job as part of a deployment.

Add secret versions through the local CLI, not Terraform variables/state. Use a password manager to generate and store the admin password, save it to a temporary local file, and submit it to Secret Manager. The API and session secret must meet the documented minimum lengths.

```sh
gcloud secrets versions add snow-melt-admin-password --data-file=/secure/temp/admin-password.txt
openssl rand -base64 48 | tr -d '\n' | gcloud secrets versions add snow-melt-admin-session-secret --data-file=-
```

Remove the temporary password file after upload. Never put either secret in `terraform.tfvars`, source control, or a `VITE_*` variable.

## 3. Build and publish the containers

Use immutable commit tags. First apply created Artifact Registry. Cloud Run expects Linux AMD64 images, so include `--platform linux/amd64` even when building from Apple Silicon. Authenticate Docker and run from the repository root:

```sh
gcloud auth configure-docker us-west1-docker.pkg.dev
docker buildx build --platform linux/amd64 --push -f apps/api/Dockerfile -t us-west1-docker.pkg.dev/YOUR_PROJECT_ID/snow-melt-containers/api:COMMIT_SHA .
docker buildx build --platform linux/amd64 --push -f apps/pipeline/Dockerfile -t us-west1-docker.pkg.dev/YOUR_PROJECT_ID/snow-melt-containers/worker:COMMIT_SHA .
```

Set those exact image URLs in `terraform.tfvars`, then run a full `terraform plan` and inspect it before `terraform apply`. The API service is publicly invokable because the public map uses it. Admin routes independently require a valid Cloudflare Access JWT, an allowlisted identity, and the password session. The API service account can invoke only the fixed admin publishing job; the scheduler service account can invoke only the scheduled job.

## 4. Initialize and deploy the public web app

Create a Cloudflare Pages project from the repository. Configure:

- Root directory: `apps/web`
- Build command: `cd ../.. && pnpm install --frozen-lockfile && pnpm --filter @snow-melt/web build`
- Build output directory: `dist`
- Pages Function binding `API_ORIGIN`: the Terraform `api_url` output (the Cloud Run service URL, no trailing slash)
- Build variable `VITE_MAP_STYLE_URL`: a production MapLibre style URL from a provider whose terms allow this use

For a personal, non-commercial pilot, [MapTiler Cloud Free](https://www.maptiler.com/cloud/pricing/) is a reasonable starting option; its free plan is limited to personal/non-commercial use and service pauses when its quota is reached. Check its current quota and [terms](https://www.maptiler.com/terms/cloud/) before launch. Restrict the browser-visible API key to the Pages/custom domain. If the project becomes commercial, choose a plan that permits commercial use.

Do not use the development OpenStreetMap raster fallback for public traffic. Configure the chosen origin in `frontend_origin` before the final Terraform apply so API CORS permits the actual site. Attach the custom domain only after the Pages deployment is working.

Cloudflare Access must add the signed `Cf-Access-Jwt-Assertion` header on requests that use the admin console. The Pages Function forwards incoming headers to Cloud Run, where the API validates signature, issuer, audience, expiry, and email allowlist. If using a custom domain, update both the Pages origin and Cloudflare Access application policy consistently.

## 5. Upload static products, trigger the first run, and verify manually

After Terraform outputs the data bucket name, upload the static derivatives. Preserve the `mt_hood/` directory level expected by `SNOW_MELT_STATIC_ROOT`:

```sh
gcloud storage rsync --recursive data/processed/static/mt_hood gs://YOUR_DATA_BUCKET/processed/static/mt_hood
```

Then run the scheduled Cloud Run Job once from the Cloud Console or `gcloud run jobs execute snow-melt-scheduled-publish --region=us-west1`. It downloads latest SNODAS inputs, fetches NWS grid data, generates current and available future frames, validates them, uploads an immutable release, and switches the public pointer only after all upload checks succeed. Review Cloud Run logs, the admin run history, source timestamps, public map tiles, point inspection, and the timeline. Manually compare representative locations against observations before presenting the forecast as useful; do not describe the heuristic as validated.

The scheduler checks at 15:00 UTC and retries at 18:00 and 21:00 UTC. This is a best-effort window based on observed archive listing times, not an upstream availability guarantee. A scheduled check retains the previous publication when today's archive is missing or today's snapshot has already been published. Checks compare the snapshot date, so a revision of an already published same-day archive requires an on-demand admin run. The first frame represents the SNODAS snapshot at 06:00 UTC; forecast frames are anchored to that time on the configured interval. The snapshot is held unchanged until processing and NWS forecast data begin: weather during this gap is not modeled. The first forecast interval can therefore be shorter than 12 hours, and the gap from the snapshot to the first future frame can exceed 12 hours. NWS may return less than seven days of usable weather; the sequence ends at the last supported interval, with at most 14 future frames. Processing, source-valid, and forecast-weather start times are recorded separately.

## Ongoing operations

- The GitHub Actions **Deploy backend** workflow runs after successful `main` CI and builds API and worker images tagged with the full commit SHA. It uses the existing GCS Terraform backend and applies a saved plan only when it contains allowed image updates and the reviewed scheduler schedule transition. A newer `main` commit invalidates a pending deployment. A manual run on `main` is available from Actions for recovery. Inspect the deployment workflow and Cloud Run logs after changes; an image deploy does not trigger a new snow forecast.
- GitHub Actions authenticates through the `snow-github/github` Workload Identity Federation provider as `snow-melt-deployer`, restricted to this repository, the deployment workflow, and `main`. Repository variables `GCP_PROJECT_ID`, `GCP_REGION`, `TF_STATE_BUCKET`, `GCP_WORKLOAD_IDENTITY_PROVIDER`, `GCP_DEPLOY_SERVICE_ACCOUNT`, `NWS_USER_AGENT`, `ADMIN_ALLOWLIST`, `CF_ACCESS_TEAM_DOMAIN`, `CF_ACCESS_AUDIENCE`, and `FRONTEND_ORIGIN` supply deployment configuration. Password and session values remain in Secret Manager.
- Terraform variables supplied by the deployment workflow are the image source of truth for each deployment. Before a manual Terraform plan or apply, update both image values in the local `terraform.tfvars` to the currently deployed images, or pass the intended image variables explicitly. Otherwise Terraform can plan to roll back a CI deployment. Review and apply unrelated infrastructure changes separately; the automated deployment guard deliberately rejects them, including project IAM changes.
- Use the admin console to save model/forecast settings and publish a new current-plus-forecast release. Draft current settings can be previewed without publishing.
- Keep manual records of validation decisions and known failure cases. The admin UI's last source retrieval time is not a validation claim.
- Monitor Cloud Run job/service errors, Scheduler delivery, storage growth, and project budget notifications. The API max instance count defaults to one while config writes use a process-level lock. Release cleanup is intentionally not automatic yet because lifecycle deletion must never remove the release currently named by `latest-publication.json`.
- Re-run static ingestion/terrain derivation only after source/grid/model changes; update the object files under `processed/static/mt_hood` as a separate reviewed operation.

## Limits and launch checks

- The repo's current static ingest command retrieves a large canopy source (roughly 3.5 GB). Run it on a machine with enough disk and memory, then retain the resulting manifest and checksum.
- The Cloud Run worker uses local ephemeral storage for scratch. Measure actual peak disk use during its first deployed publish before relying on the default job disk allocation; increase the Cloud Run Job ephemeral disk limit if needed.
- GCS volume mounts are used for API filesystem reads and control JSON files. Large raster output is uploaded with the Cloud Storage SDK. Test the mounted-file visibility and permissions in the deployed environment before opening the beta.
- No production deployment, domain registration, or paid map provider setup is included in this repository change. Those require the operator's cloud accounts and project values.
