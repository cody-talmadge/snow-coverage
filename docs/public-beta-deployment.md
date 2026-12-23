# Public beta deployment

This runbook deploys Winter Terrain as a small public beta. It uses Cloudflare Pages for the static React UI and same-origin API proxy, Cloud Run for the API and two pipeline jobs, Cloud Storage for private data/control files, and Cloud Scheduler for two-hour forecast refreshes. Terraform manages the GCP resources. Cloudflare Pages and Access are configured in Cloudflare because they are outside the Google provider here. `snow_region` selects either `mt_hood` or `pnw`; PNW frontend builds also need `VITE_REGION=pnw`.

The snow model and forecast are experimental. This is a deployment path, not a scientific validation sign-off. The public app must retain that qualification and show data freshness. Terraform now defaults `snow_region` to `pnw`; upload the PNW static data before applying so the new API revision has its region files available. The PNW region uses a 300 m grid.

## Check production job duration

The protected Admin console's Job history shows elapsed pipeline time for both manual and scheduled runs. Cloud Run workers also write a structured `snow_pipeline_job_finished` log entry with `duration_seconds`, `status`, `job_type`, and `region`.

In Cloud Logging Logs Explorer, filter on:

```text
resource.type="cloud_run_job"
jsonPayload.event="snow_pipeline_job_finished"
jsonPayload.region="pnw"
```

For Cloud Run's execution-level duration and status, open **Cloud Run → Jobs**, select the scheduled or admin job, then select an execution. Google documents the [execution list and details](https://cloud.google.com/run/docs/managing/job-executions) and [job logs](https://cloud.google.com/run/docs/logging#viewing_logs_in_cloud_run).

## Before starting

- Choose a GCP project with billing enabled. `us-west1` is the default so compute and buckets stay in Oregon.
- Install and authenticate `gcloud`, Docker, and Terraform 1.6 or newer. Use a user or CI identity that can enable APIs, create IAM bindings, buckets, service accounts, Cloud Run resources, Scheduler resources, and Secret Manager resources.
- Create a Cloudflare account/project for Pages. Use `https://winterterrain.com` as the permanent public origin and set it as `frontend_origin`. Keep the project's `*.pages.dev` address available as a deployment fallback.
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

For Mt. Hood, run the default static ingestion and terrain derivation. For PNW, pass `--region pnw` to each pipeline command and review the generated manifest and outputs. Upload the static products after the foundation apply creates the data bucket and before the full apply deploys the PNW API and jobs:

```sh
pnpm data:pnw:static
pnpm data:pnw:terrain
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
- The tracked `apps/web/.env.production` sets `VITE_REGION=pnw`; only set this in Pages build settings if overriding the tracked production value.
- Pages Function binding `API_ORIGIN`: the Terraform `api_url` output (the Cloud Run service URL, no trailing slash)
- The production style is set in the tracked `apps/web/.env.production` file to `https://tiles.stadiamaps.com/styles/outdoors.json`. You can override `VITE_MAP_STYLE_URL` in the Pages build settings if you choose another style. The production build fails if the effective URL is absent or not HTTPS. Outdoors supplies outdoor-focused vector linework and labels; the app adds a subtle Stadia Terrarium hillshade beneath that linework.

### Basemap provider launch decision

**Stadia Maps is the selected provider for the current personal, non-monetized trial.** The MapLibre style is Stadia Outdoors at `https://tiles.stadiamaps.com/styles/outdoors.json`. It styles paths and tracks, ski pistes, and cable cars/lifts where those features are present in the underlying OpenStreetMap data. A low-strength Stadia Terrarium hillshade is added underneath the style's vector linework so terrain relief is visible while trails, roads, and lifts stay clear. This requires a renderer change as well as the style URL change.

Stadia Outdoors' cable-car strokes are restyled with a darker, thicker casing and a light dashed center. However, inspection of Stadia's live Mt. Hood vector tiles found piste features but no cable-car geometries. The app therefore also layers OpenSnowMap's transparent piste-only tiles below place labels; those tiles include ski pistes and aerialways and fill this data gap. OpenSnowMap requires a valid browser referer, prohibits bulk downloads, and requires attribution to OpenStreetMap contributors (ODbL) and OpenSnowMap (CC BY-SA); the map source supplies this attribution to MapLibre's always-visible control. OpenStreetMap ski lifts must be mapped as `aerialway=*`; if a lift is absent from OpenSnowMap too, the source data needs correction.

Use Stadia's **domain-based authentication** for the production browser app. Stadia recommends it for production websites; it requires no API key or app code and validates the browser's `Origin` and `Referer` headers. In the Stadia dashboard, open **Manage Properties**, select the property for this app, then add the exact production hostname (the project's `*.pages.dev` hostname and custom domain, if used). Add a narrowly scoped wildcard only if branch preview hostnames need access. Local development on `localhost` or `127.0.0.1` does not need authentication, subject to Stadia's strict local development rate limits.

For local development, copy `apps/web/.env.example` to `apps/web/.env`; Vite reads the style URL at build/dev-server startup. Cloudflare Pages uses the committed production style by default. If you override it in Pages settings, set it for both Production and Preview deployments, then trigger a new build. Environment values are injected at build time, so changing the dashboard value does not update an already-built deployment. Do not add an API key to this URL when using domain-based auth. If you choose API-key authentication instead, Stadia requires the key on the style URL so it can propagate auth to the style's data sources; that key will be public in the browser bundle and must be restricted to the app's allowed domains.

MapLibre reads the tile sources, glyphs, sprites, and attribution from the selected style JSON. Stadia's hosted Outdoors style publishes attribution for its Stadia Maps/OpenMapTiles/OpenStreetMap content; the added Terrarium DEM source also declares terrain data credit for U.S. Geological Survey 3DEP/NED, GMTED2010, and SRTM. The app retains the full MapLibre attribution control (`compact: false`) and positions it above the mobile timeline. If the configured style fails at runtime, the app switches to a plain local background and shows a reload message; it does not silently issue fallback traffic to OSM.

The Stadia Free plan currently includes 200,000 credits/month; a standard vector basemap tile costs one credit. Free use is limited to non-commercial purposes, and reaching the quota without paid additional usage results in HTTP 429 responses. The owner has stated this is currently a personal, non-monetized project, which fits Stadia's documented free-tier examples. If the project becomes monetized or is operated by a for-profit organization, review Stadia's commercial-use definition and move to an eligible paid plan such as Starter. Confirm the active trial's end date and post-trial plan in the Stadia dashboard.

Official references: [Stadia Outdoors style](https://docs.stadiamaps.com/map-styles/outdoors/), [Stadia Terrarium and other tilesets](https://docs.stadiamaps.com/tilesets/), [OpenSnowMap tile use](https://www.opensnowmap.org/iframes/about.eng.html), [terrain data attribution](https://github.com/tilezen/joerd/blob/master/docs/attribution.md), [Stadia attribution](https://docs.stadiamaps.com/attribution/), [Stadia browser authentication](https://docs.stadiamaps.com/authentication/), [Stadia pricing and credits](https://stadiamaps.com/pricing/), and [Stadia commercial-use FAQ](https://stadiamaps.com/faqs/).

Configure `https://winterterrain.com` in `frontend_origin` before the final Terraform apply so API CORS permits the actual site. After the Pages deployment is working, attach `winterterrain.com` under Workers & Pages > the `snow-coverage-beta` project > Custom domains. Add `www.winterterrain.com` there too if it should resolve; configure a redirect to the apex hostname if you want one canonical address. Keep the `snow-coverage-beta.pages.dev` project hostname as the Pages target and fallback.

Cloudflare Access must add the signed `Cf-Access-Jwt-Assertion` header on requests that use the admin console. The Pages Function forwards incoming headers to Cloud Run, where the API validates signature, issuer, audience, expiry, and email allowlist. Add `winterterrain.com` to the Stadia Maps allowed hostnames, and update the Cloudflare Access application policy for the custom hostname. If the GitHub repository is renamed, also update the Google Cloud Workload Identity Federation repository condition; it is restricted to the repository name that was current when configured.

## 5. Upload static products, trigger the first run, and verify manually

Before the full apply (or before deploying the region change to an existing environment), upload the static derivatives to the existing data bucket. Preserve the `pnw/` directory level expected by `SNOW_MELT_STATIC_ROOT`:

```sh
gcloud storage rsync --recursive data/processed/static/pnw gs://YOUR_DATA_BUCKET/processed/static/pnw
```

Then run the scheduled Cloud Run Job once from the Cloud Console or `gcloud run jobs execute snow-melt-scheduled-publish --region=us-west1`. It downloads latest SNODAS inputs, fetches NWS grid data, generates current and available future frames, validates them, uploads an immutable release, and switches the public pointer only after all upload checks succeed. A successful PNW publication is needed before the PNW API has a published map layer. Review Cloud Run logs, the admin run history, source timestamps, public map tiles, point inspection, and the timeline. Manually compare representative locations against observations before presenting the forecast as useful; do not describe the heuristic as validated.

The deployed scheduler runs every two hours. Each refresh reuses the latest SNODAS snapshot until a newer one is available, applies RTMA temperature and MRMS Pass 2 precipitation analyses to elapsed hours, fills elapsed and future gaps with previously saved NDFD inputs when they cover those intervals, and prefers the latest NDFD forecast where available. Uncovered elapsed spans use the nearest RTMA temperature and assume zero precipitation, or neutral temperature and zero precipitation when no observation is available. For uncovered future gaps before later NDFD intervals, it uses the next available forecast temperature and assumes zero precipitation; these assumptions are recorded in forecast metadata. It publishes through the last future interval it can support. If no future NDFD interval is available, it publishes one persistence frame at the next forecast boundary using the last observed temperature and zero precipitation, or neutral temperature and zero precipitation when no recent analysis is available. Invalid inputs other than uncovered weather retain the prior publication. Weather source intervals and forecast-filled or assumed gaps are recorded in the forecast manifest. NDFD QPF coverage can limit the future sequence to less than seven days.


## Ongoing operations

- The GitHub Actions **Deploy backend** workflow runs after successful `main` CI and builds API and worker images tagged with the full commit SHA. It uses the existing GCS Terraform backend and applies a saved plan only when it contains allowed image updates and the reviewed scheduler schedule transition. A newer `main` commit invalidates a pending deployment. A manual run on `main` is available from Actions for recovery. Inspect the deployment workflow and Cloud Run logs after changes; an image deploy does not trigger a new snow forecast.
- GitHub Actions authenticates through the `snow-github/github` Workload Identity Federation provider as `snow-melt-deployer`, restricted to this repository, the deployment workflow, and `main`. Repository variables `GCP_PROJECT_ID`, `GCP_REGION`, `TF_STATE_BUCKET`, `GCP_WORKLOAD_IDENTITY_PROVIDER`, `GCP_DEPLOY_SERVICE_ACCOUNT`, `NWS_USER_AGENT`, `ADMIN_ALLOWLIST`, `CF_ACCESS_TEAM_DOMAIN`, `CF_ACCESS_AUDIENCE`, and `FRONTEND_ORIGIN` supply deployment configuration. Password and session values remain in Secret Manager.
- Terraform variables supplied by the deployment workflow are the image source of truth for each deployment. Before a manual Terraform plan or apply, update both image values in the local `terraform.tfvars` to the currently deployed images, or pass the intended image variables explicitly. Otherwise Terraform can plan to roll back a CI deployment. Review and apply unrelated infrastructure changes separately; the automated deployment guard deliberately rejects them, including project IAM changes.
- Use the admin console to save model/forecast settings and publish a new current-plus-forecast release. Draft current settings can be previewed without publishing.
- Keep manual records of validation decisions and known failure cases. The admin UI's last source retrieval time is not a validation claim.
- Monitor Cloud Run job/service errors, Scheduler delivery, storage growth, and project budget notifications. The API max instance count defaults to one while config writes use a process-level lock. Release cleanup is intentionally not automatic yet because lifecycle deletion must never remove the release currently named by `latest-publication.json`.
- Re-run static ingestion/terrain derivation only after source/grid/model changes; update the object files under `processed/static/pnw` as a separate reviewed operation.

## Limits and launch checks

- The repo's current static ingest command retrieves a large canopy source (roughly 3.5 GB). Run it on a machine with enough disk and memory, then retain the resulting manifest and checksum.
- The Cloud Run worker uses local ephemeral storage for scratch. Measure actual peak disk use during its first deployed publish before relying on the default job disk allocation; increase the Cloud Run Job ephemeral disk limit if needed.
- GCS volume mounts are used for API filesystem reads and control JSON files. Large raster output is uploaded with the Cloud Storage SDK. Test the mounted-file visibility and permissions in the deployed environment before opening the beta.
- The Stadia style URL is configured in source and the local `.env.example` is provided, but Stadia property domains still need to be set in the owner's account. No live deployment or infrastructure was changed.
