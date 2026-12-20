# Private condition reports

Condition reports are submitted to the FastAPI service and stored in the private Firestore Native database `condition_reports` collection. Anonymous clients cannot read Firestore. The API stores report coordinates and notes so the owner can compare field observations with model data; it does not ask for names or email addresses. Reports have a `new`, `reviewed`, or `excluded` review status. The owner can filter by observation date/status and export CSV in the protected Admin panel.

The report form defaults to the actual current time in `America/Los_Angeles`, regardless of the map timeline. It sends an offset-aware timestamp; the API stores UTC. The API allows at most five minutes of future clock tolerance and a ten-year past window. Its first-release pilot region validation uses the Mt. Hood bounds `[-122.45, 45.18, -121.25, 45.82]`. Notes are limited to 500 characters, and depth is limited to 0–1,000 inches.

The API matches an observation to the newest frame in the currently available publication whose valid time is no later than the observation. It stores the frame time, time mismatch, forecast lead, publication/config versions, and estimated depth. When readable, it also stores the current publication estimate and raw SNODAS baseline with their publication/source timestamps, so those values are not mistaken for historical context. It records `missing` or `no_prediction_at_observation_time` when context cannot be supplied. This is a best available current publication match; it does not reconstruct which historical publication was visible at a past observation time. A future selected in the map is never submitted as an observation.

## Local development

By default, non-production runs use an atomic local JSON file at `API_CONTROL_ROOT/condition-reports.json` (or `CONDITION_REPORTS_FILE` if set). This keeps local development and tests independent of cloud credentials. Set `CONDITION_REPORTS_BACKEND=firestore` and `FIRESTORE_EMULATOR_HOST=127.0.0.1:8080` to use the Firestore emulator. Production selects Firestore and uses the Cloud Run service account.

## Deployment

The Terraform changes create the default Firestore database in `firestore_location` (defaults to `us-west1`), enable the Firestore API, and give the API service account `roles/datastore.user`. Firestore location is fixed after creation. The database has deletion protection enabled and an `ABANDON` deletion policy so a routine Terraform destroy does not remove report data.

Owner deployment steps:

1. Review `terraform plan` carefully. Confirm the default database is not already owned by another Terraform state and that `us-west1` is the intended permanent data location. Only one Firestore database per project receives the free quota.
2. Apply Terraform to create/attach the database and grant the API identity access.
3. Build and deploy the API image with the new `google-cloud-firestore` dependency. Deploy the frontend Pages build.
4. In Cloudflare, add a rate limit rule for `POST /api/conditions` and keep the API origin configured as the existing Cloud Run service. On Cloudflare-proxied requests, the API keys its eight-submissions-per-hour in-process limit from `CF-Connecting-IP`; direct origin requests fall back to the socket peer and the API never trusts `X-Forwarded-For`. The limit resets on instance restart. A direct-origin caller can forge Cloudflare headers, so this is a basic abuse barrier rather than a DDoS boundary. Keep the Cloudflare rate limit enabled as well.
5. Verify one private submission, owner-only admin review, status update, and CSV export before announcing the feature.

## Cost estimate

For 1,000 unique monthly users, assume 20% submit one report each, for 200 reports/month; each document plus index data averages 4 KiB; owner review/export is done ten times monthly; and no backup/PITR feature is enabled. That is about 200 report writes, about 2,400 document reads including idempotency checks and ten full-list admin reviews, under 1 MiB of new stored report data, and well under 1 GiB of CSV transfer. Firestore's currently published free quota includes 50,000 document reads/day, 20,000 writes/day, 1 GiB stored data, and 10 GiB/month outbound transfer, so the estimated incremental Firestore charge is **$0/month** while the project remains within its free quota and the existing database is eligible for it ([Firestore pricing](https://firebase.google.com/docs/firestore/pricing)).

Assume report submission adds 200 short requests/month to the existing API service, 1 second at 1 vCPU and 512 MiB each. That's about 200 vCPU-seconds and 100 GiB-seconds, within Cloud Run's published free allocation for request-based billing if the project has not used it elsewhere; expected incremental API compute is **$0/month** under that assumption ([Cloud Run pricing](https://cloud.google.com/run/pricing)). This excludes existing service baseline, network beyond free quota, other project consumption, and any future retention/backup policy. Terraform's database resource itself has no fixed monthly charge; usage, project quota, region, and account-wide free-tier consumption determine the bill.

## Checks

Focused report API and UI tests are in `apps/api/tests/test_condition_reports.py` and `apps/web/src/components/ConditionReportForm.test.tsx`. The API uses the local JSON backend in tests. Deployment has not been applied; Terraform resources remain reviewable in a plan.
