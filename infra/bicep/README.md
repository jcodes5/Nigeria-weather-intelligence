# NWI Azure infrastructure (Bicep)

This directory contains the **Phase 3** infrastructure-as-code for the Azure
Integration deployment stage. **No Azure resources have been provisioned and
no deployment workflow has been run against Azure.** The templates are
validated offline with the Bicep CLI and are the foundation for the first
approved cloud deployment.

## What is defined

| File | Resources |
| --- | --- |
| `foundation.bicep` | Log Analytics workspace (`log-*`), Storage account + private `nwi-data` Blob container (`st*`), Azure Container Registry Basic with admin user disabled (`cr*`), PostgreSQL Flexible Server 16 + database `nwi` + `AllowAzureServices` firewall rule (`pg-*`), Container Apps environment (`cae-*`), user-assigned identities for API/jobs and web (`id-*-api-*`, `id-*-web-*`), least-privilege role assignments, action group and monthly budget alerts. |
| `apps.bicep` | Internal-ingress API Container App (`ca-*-api-*`), external-ingress web Container App (`ca-*-web-*`), manual Alembic migration Container Apps Job (`job-*-migrate-*`, admin DB URL), manual least-privilege role provisioning job (`job-*-db-role-*`, runs `scripts/provision_db_role.py`), scheduled pipeline tick job (`job-*-pipeline-*`, app DB role, default cron `30 */6 * * *` UTC, default 168 h ingest horizon, 3600 s replica timeout), and an Azure Monitor scheduled query alert for API 5xx logs. API/pipeline use the least-privilege app role; only migration/role provisioning use the admin URL. API enables rate limiting (`NWI_RATE_LIMIT_ENABLED=true`, 300 req/60 s, trusted rightmost `X-Forwarded-For`). |

Key configuration choices:

- **Images** are pulled from ACR using user-assigned managed identities:
  - `apiIdentity` has `AcrPull` on the ACR and `Storage Blob Data Contributor`
    on the storage account; it is used by the API, migration job and pipeline
    job. The pipeline job needs Blob read/write; `AZURE_CLIENT_ID` is set for
    `DefaultAzureCredential`.
  - `webIdentity` has only `AcrPull`. The web app has no Blob access.
- **Storage** has shared-key access and anonymous Blob access disabled. The
  container is private. The app connects using `NWI_AZURE_STORAGE_ACCOUNT_URL`
  and managed identity (no storage key).
- **PostgreSQL** defaults to Burstable `Standard_B1ms`, 32 GB storage, 7-day
  backup retention, no geo-redundant backup/HA. The integration stage enables
  public access with the Azure-services firewall rule (`0.0.0.0`) and TLS in
  the connection string (`sslmode=require`). This is **not** the production
  private-network design; see remaining gaps below.
- **Container Apps**:
  - API: internal ingress only (port 8000, HTTPS), readiness probe on
    `/api/v1/health`, liveness/startup on `/`, scale-to-zero default
    (`minReplicas=0`, `maxReplicas=2`).
  - Web: external ingress (port 3000, HTTPS), scale-to-zero default. The web
    image is built with `NWI_API_INTERNAL_URL` set to
    `https://<api-app>.internal.<environment-default-domain>` because Next.js
    bakes rewrites at build time.
  - API CORS is restricted to the web app's HTTPS origin.
- **Database roles**: the migration job runs as the PostgreSQL admin URL and
  the manual `job-*-db-role-*` job runs `scripts/provision_db_role.py` to
  create/update the least-privilege `nwi_app` role (CONNECT, schema USAGE,
  table/sequence DML; no CREATE on `public`, no write on `alembic_version`).
  API and pipeline jobs use the app role URL; only migration and role
  provisioning receive the admin URL secret.
- **Secrets**: the PostgreSQL admin password and app-role password are passed
  as secure Bicep parameters and stored as Container Apps secrets
  (`admin-database-url`, `app-database-url`, `app-db-password`). They are not
  committed to the repository and are not in the image. Key Vault wiring is a
  remaining production hardening item.
- **API edge hardening (code/config):** Next.js and API responses set HSTS and
  the standard security headers; API CORS is restricted to the web HTTPS
  origin; API rate limiting is enabled in Bicep (`300 req / 60 s`, in-process
  single-replica fixed window, trusted rightmost `X-Forwarded-For`). HSTS is
  sent by the apps and Container Apps terminates HTTPS in front of them.
- **Cost controls**: monthly budget with 80% actual and 100% forecasted email
  notifications, action group for alerts, scale-to-zero apps, scheduled
  pipeline ticks aligned to 6-hour cycles, retention env settings, and 30-day
  Log Analytics retention by default. PostgreSQL and ACR have fixed costs while
  they exist; delete the resource group to stop all spend.

## Prerequisites (when Azure deployment is approved)

1. Confirm the Azure subscription and credit/budget position, region
   availability (including PostgreSQL Flexible Server `B1ms` and Container
   Apps Jobs) and resource providers. The workflow's default region is
   `westeurope`; change it if needed.
2. Create a resource group (or grant subscription permission to create it).
3. Create an Entra ID app registration/service principal for GitHub OIDC and
   add a federated credential for the GitHub environment:
   - issuer: `https://token.actions.githubusercontent.com`
   - audience: `api://AzureADTokenExchange`
   - subject: `repo:<owner>/<repo>:environment:azure-integration` (or
     `azure-staging` for the staging environment).
4. Assign the deployment identity these least-privilege roles at the resource
   group scope:
   - `Contributor` (create/update resources in the resource group),
   - `User Access Administrator` (create the role assignments in the Bicep),
   - `AcrPush` (push images to the ACR from the workflow; needed because ACR
     admin user is disabled).
   The identity also needs permission to create a resource group if it does not
   already exist.
5. Register these resource providers if they are not already registered:
   `Microsoft.App`, `Microsoft.OperationalInsights`, `Microsoft.Storage`,
   `Microsoft.ContainerRegistry`, `Microsoft.DBforPostgreSQL`,
   `Microsoft.ManagedIdentity`, `Microsoft.Insights`,
   `Microsoft.Authorization`, `Microsoft.Consumption`.
6. Create GitHub environment `azure-integration` and configure secrets:
   - `AZURE_CLIENT_ID`, `AZURE_TENANT_ID`, `AZURE_SUBSCRIPTION_ID`
   - `NWI_POSTGRES_ADMIN_PASSWORD` (12+ characters; a strong generated
     password; used only by migration and role-provisioning jobs)
   - `NWI_APP_DB_PASSWORD` (12+ characters; least-privilege app DB role
     password used by API/pipeline)
   - `NWI_ALERT_EMAIL` (budget and 5xx alert notifications)
   Optionally protect the environment with required reviewers.

No Azure credentials should be pasted into commands or committed to the
repository.

## Offline validation (performed locally)

Requires the Bicep CLI (validated locally with Bicep CLI `0.50.24`):

```powershell
bicep build infra\bicep\foundation.bicep --outfile "$env:TEMP\foundation.json"
bicep build infra\bicep\apps.bicep --outfile "$env:TEMP\apps.json"
```

Both templates build with exit code 0 and no diagnostics. CI's `infra` job
repeats this validation with `az bicep build` and does not authenticate to
Azure.

## Deploying the Integration stage (manual workflow)

Run the **Deploy Azure integration** workflow from GitHub Actions
(`.github/workflows/deploy-azure.yml`, `workflow_dispatch`) in environment
`azure-integration`. The workflow:

1. Validates inputs/secrets, logs in with OIDC, validates both Bicep templates,
   and ensures the resource group exists.
2. Deploys `foundation.bicep`.
3. Builds and pushes `nwi-api:<sha12>` and `nwi-web:<sha12>` to the new ACR
   (the web build receives the internal API URL from the foundation outputs).
4. Deploys `apps.bicep` with those images, runs the admin migration job, then
   runs the database role provisioning job (creating/updating the app-role
   permissions).
5. Unless skipped, starts the scheduled `nwi-pipeline tick` job (as the app
   role) once on demand and waits for it to succeed.
6. Runs `scripts/smoke_check.py` against the web origin: pages, health
   database/storage checks, fresh published GFS and ECMWF runs, models,
   location search, point forecast, map frames and model comparison.
7. Writes a deployment summary and removes temporary parameter files.

Manual equivalent commands (for an approved operator with Azure CLI login):

```powershell
# 1. Validate templates (safe; no Azure changes)
az bicep build --file infra/bicep/foundation.bicep --stdout > $null
az bicep build --file infra/bicep/apps.bicep --stdout > $null

# 2. Optional preview for an existing logged-in operator
az deployment group what-if -g rg-nwi-integration `
  -f infra/bicep/foundation.bicep `
  -p baseName=nwi environmentName=integration location=westeurope `
     postgresAdminPassword="$env:NWI_POSTGRES_ADMIN_PASSWORD" `
     budgetAmount=25 alertEmail="$env:NWI_ALERT_EMAIL"
```

The two-stage split (`foundation.bicep` then images then `apps.bicep`) is
intentional: the web image needs the API internal FQDN from the created
Container Apps environment at build time.

### Smoke check locally or against any origin

```powershell
# Against the deployed web origin (also used by the workflow)
python scripts\smoke_check.py --base-url https://<web-fqdn> --wait-seconds 300

# Against the local standalone build + fixture API
python scripts\smoke_check.py --base-url http://127.0.0.1:3000 --allow-stale
```

The script is dependency-free, assumes no specific run id/date, exits non-zero
on any failure, and labels stale data as a failure unless `--allow-stale` is
passed.

## Rollback and redeploy

- Each deployment builds images tagged with the 12-character Git SHA. ACR
  retains previous tags, providing the previous deployable image pair.
- Roll back by dispatching the workflow with `image_tag=<previous-sha12>`,
  `skip_migration=true` (also skips role provisioning; schema/role should
  already be compatible) and `skip_pipeline_run=true` (keep the last
  known-good processed data). Verify with `scripts/smoke_check.py`.
- Roll back database schema changes only through a reviewed Alembic
  migration; do not manually edit `alembic_version`. Keep migrations
  backwards-compatible with the previous app image.
- If a provider failure leaves the latest cycle missing or failed, do not
  publish manually: keep the last published run (freshness labels it
  delayed/stale) and rerun the pipeline job after provider recovery.
- To stop all Azure spend, delete the resource group (`az group delete -n
  rg-nwi-integration --yes`) after exporting any data/configuration you need.

## Remaining gaps before a public/production launch

These are intentional Phase 3/5 boundaries, not claims of completion:

- No Azure deployment, role assignment propagation, job execution, alert
  firing, Azure backup restore or rollback drill has been exercised against
  real Azure yet. Local PostgreSQL 16 tests verified role provisioning and
  `pg_dump`/`pg_restore`; local/CI scanning and headers/rate-limit tests pass.
- Key Vault references for database secrets (currently Container Apps secrets
  populated from secure deployment parameters).
- VNet integration, private endpoints for PostgreSQL/Blob/ACR and removal of
  the PostgreSQL `AllowAzureServices` firewall rule.
- Rate limiting is an in-process single-replica store; use a shared backend
  (e.g. Redis) before scaling API replicas. Verify trusted rightmost
  `X-Forwarded-For` extraction from Container Apps logs after deployment.
- Custom domain/TLS, WAF and validation of the Container Apps ingress/CORS/HSTS
  path in Azure.
- Stale-data/provider-failure/pipeline-job-failure alerts beyond the API 5xx
  scheduled query alert; verify the log query against live
  `ContainerAppConsoleLogs_CL` telemetry after deployment.
- GitHub Actions security/scan jobs and Trivy image scanning have not run on
  GitHub; an Azure managed PostgreSQL restore drill remains pending.
