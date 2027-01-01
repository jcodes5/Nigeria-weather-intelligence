# Phase 3 report — Azure Integration deployment readiness (offline)

Date: 1 January 2027. Repository baseline: `52bfdd0` plus the uncommitted Phase 2 and Phase 3 working-tree changes. Scope: prepare the next phase identified in the Implementation Plan (Weeks 15–16 hardening/release and Azure Integration stage) by adding infrastructure-as-code, an OIDC deployment workflow and a post-deployment smoke check. **No Azure resources were provisioned, no cloud deployment was performed, no Azure credentials were created or used, and no commit/push was made.**

> Related records: [PHASE2_REPORT.md](PHASE2_REPORT.md), [RUNBOOK.md](RUNBOOK.md) §9–§10, [ARCHITECTURE_DECISIONS.md](ARCHITECTURE_DECISIONS.md) ADR-021, [infra/bicep/README.md](../infra/bicep/README.md), [ASSESSMENT.md](ASSESSMENT.md).
>
> **Phase 5 update:** the workflow and `apps.bicep` were later extended with the least-privilege app DB role job, `NWI_APP_DB_PASSWORD`, rate-limit environment settings and identity-only/HSTS-capable runtime configuration; see [PHASE5_REPORT.md](PHASE5_REPORT.md) and [RELEASE_CHECKLIST.md](RELEASE_CHECKLIST.md). The validation record below remains the Phase 3 evidence snapshot.

## 1. Deliverables

| Area | What was added |
| --- | --- |
| Azure foundation IaC | `infra/bicep/foundation.bicep`: Log Analytics workspace, Storage account with shared-key/public access disabled and private `nwi-data` container, ACR Basic with admin user disabled, PostgreSQL Flexible Server 16 (Burstable `B1ms`, 32 GB, 7-day backups, Azure-services firewall rule for the integration stage) + `nwi` database, Container Apps environment, two user-assigned identities with least-privilege role assignments, action group, and monthly budget alerts (80% actual / 100% forecasted). |
| Azure application IaC | `infra/bicep/apps.bicep`: API Container App (internal ingress, managed identity for ACR pull and Blob access, readiness/liveness/startup probes, scale-to-zero), web Container App (external ingress, web-only identity, scale-to-zero), manual migration job (`alembic upgrade head`), scheduled pipeline tick job (`nwi-pipeline tick`, default cron `30 */6 * * *` UTC), and an Azure Monitor scheduled query alert for API 5xx response logs. |
| OIDC deployment workflow | `.github/workflows/deploy-azure.yml` (`workflow_dispatch`, GitHub environment `azure-integration`/`azure-staging`): validates inputs/secrets, logs in via OIDC, validates Bicep, deploys foundation, builds/pushes SHA-tagged API and web images to ACR (web built with the API internal HTTPS URL), deploys apps/jobs, runs migration and optional initial pipeline tick, runs `scripts/smoke_check.py`, writes a summary, and cleans up temporary parameter files. Supports redeploy/rollback via an existing `image_tag` and `skip_migration`/`skip_pipeline_run` flags. |
| Smoke check | `scripts/smoke_check.py`: dependency-free HTTP checker for web pages, health database/storage/freshness, expected published models, models endpoint, location search, point forecast, map frames and two-model comparison. Fails on stale data unless `--allow-stale` is set. |
| CI validation | New `infra` job in `.github/workflows/ci.yml` builds both Bicep templates with `az bicep build` (no Azure authentication). |
| Documentation | `infra/bicep/README.md` (resources, prerequisites, GitHub OIDC/environment secrets, deployment, rollback, gaps), `docs/RUNBOOK.md` §9–§10 updates, `docs/ARCHITECTURE_DECISIONS.md` ADR-021 and deferred decisions, `README.md` status/layout/limitations, this report. |

## 2. Design decisions

- **Two-stage deployment.** `foundation.bicep` is deployed first so the ACR, storage, PostgreSQL, environment, identities and log workspace exist. The API internal FQDN is an output; images are then built/pushed (the web image bakes `NWI_API_INTERNAL_URL` at build time), and `apps.bicep` deploys those images as Container Apps/jobs. `image_tag` can skip rebuilding for rollback.
- **Internal API, external web.** Browser traffic uses the Next.js same-origin `/api/*` rewrite; the API Container App uses internal ingress only. Thus the public surface is the web app, and CORS is restricted to the web HTTPS origin.
- **Managed identity over keys.** ACR admin user is disabled; storage shared-key and anonymous access are disabled. Both identities get `AcrPull`; only the API/jobs identity gets `Storage Blob Data Contributor`. `AZURE_CLIENT_ID` is passed to the API/jobs for `DefaultAzureCredential`.
- **Integration-stage sizing/security.** PostgreSQL uses the documented `B1ms`/32 GB baseline with public access + `AllowAzureServices` and TLS required, and the database password is a Container Apps secret populated from a secure deployment parameter. This is deliberate for an integration/test stage; Key Vault, VNet/private endpoints, least-privilege DB roles and custom domain/HSTS/WAF remain production gaps.
- **Cost controls.** Monthly budget email alerts, action group, scale-to-zero Container Apps, 4 scheduled pipeline ticks/day aligned with provider cycles, retention settings in job/API env, and 30-day log retention. The workflow and templates do not claim exact costs; PostgreSQL/ACR incur fixed charges while provisioned.
- **Deployment identity.** The GitHub OIDC service principal needs `Contributor`, `User Access Administrator` and `AcrPush` on the target resource group (or equivalent), documented in `infra/bicep/README.md`.
- **No secrets in repo.** Only secret names are referenced. `NWI_POSTGRES_ADMIN_PASSWORD` and `NWI_ALERT_EMAIL` come from GitHub environment/repository secrets. Temporary parameter files are removed at the end of the workflow (and on failure).

## 3. Verification actually performed (local, 1 January 2027)

All checks below were local/offline. **No Azure deployment evidence exists.**

| Check | Command | Result |
| --- | --- | --- |
| Bicep foundation compile | `bicep build infra\bicep\foundation.bicep --outfile <temp>` (Bicep CLI `0.50.24`) | Exit 0, no diagnostics |
| Bicep apps compile | `bicep build infra\bicep\apps.bicep --outfile <temp>` (Bicep CLI `0.50.24`) | Exit 0, no diagnostics |
| Workflow YAML parse | PyYAML load of `.github/workflows/ci.yml` and `deploy-azure.yml` | Both parsed |
| Workflow shell syntax | Extracted all `run:` blocks from both workflows and ran Git Bash `bash -n` | 0 syntax errors across all steps |
| Smoke check compile | `.\.venv\Scripts\python.exe -m py_compile scripts\smoke_check.py` | Exit 0 |
| Smoke check against standalone web + deterministic fixture | Started `scripts/e2e_fixture_api.py` (8001) and production standalone web (3011), ran `scripts/smoke_check.py --base-url http://127.0.0.1:3011 --allow-stale` | **11 passed, 0 failed**, exit 0 |
| Smoke check stale guardrail | Same fixture without `--allow-stale` | **10 passed, 1 failed**, exit 1 (`stale models: ['ecmwf', 'gfs']`; fixture runs are dated 2026-12-27, current date 2027-01-01) — correct failure behaviour |
| Offline Python suite | `.\.venv\Scripts\python.exe -m pytest -q` | **78 passed, 2 skipped, 1 warning** in 48.69 s (exit 0); unchanged from Phase 2 (two env-gated integration tests skipped) |

The fixture web/API test uses only `tests.synthetic` test data and temporary directories. The Bicep compiler validates resource types/properties but cannot validate Azure runtime behaviour, quotas, role-assignment permissions, network connectivity, log table schemas or alert firing.

## 4. Not verified / not done

- **No Azure provisioning or deployment:** no resource group, ACR, storage account, PostgreSQL server, Container Apps environment/apps/jobs, managed identity, role assignment, Log Analytics workspace, action group or budget was created. No `az deployment what-if` was run (no Azure login).
- **Workflow not executed:** OIDC federation, GitHub environment secrets, `az acr login`/`docker push` with the deployment identity, image pulls via managed identity and job starts have not been run on GitHub or Azure. The new `infra` CI job has not run on GitHub either.
- **Runtime behaviour untested:** Container Apps internal HTTPS FQDN between web and API, startup/readiness probes, migration/pipeline jobs in Azure, scheduled cron trigger, PostgreSQL firewall connectivity, `DefaultAzureCredential` with user-assigned identity, and the API 5xx scheduled query alert query/table schema require first-deployment validation.
- **Rollback/restore not drilled:** previous-image rollback procedure is documented and supported by workflow inputs, and PostgreSQL has 7-day backups configured, but neither a rollback nor a restore has been exercised.
- **Remaining public-launch gaps:** Key Vault wiring, VNet/private endpoints, least-privilege DB roles, custom domain/TLS/HSTS/WAF, API rate limiting/abuse protection, dependency/image scanning, job-failure/stale-data alerts beyond the API 5xx query, live browser/accessibility testing against the Azure stack, and products (7-day horizon, LGA, reviewed translations, difference view).
- **Decision/approval still needed:** subscription/credit position, Azure region and free-tier availability, budget ceiling (`budgetAmount` default 25 in billing currency), and explicit approval to provision and spend Azure credit.

## 5. Next steps after approval

1. Confirm subscription, region, budget and the OIDC service principal role assignments; configure the `azure-integration` GitHub environment secrets.
2. Dispatch **Deploy Azure integration** and verify foundation outputs, migration job logs, pipeline job publication, `scripts/smoke_check.py`, Log Analytics logs and the API 5xx alert query.
3. Verify the budget/action group and test a deliberate non-production 5xx/alert path; run a PostgreSQL restore drill to a separate server; test rollback using an older `image_tag`.
4. Address production hardening (Key Vault, private networking, DB roles, rate limiting, domain/HSTS/WAF, dependency/image scanning, stale/provider/job alerts) before any public launch.
5. Only then proceed to the product gaps prioritised in `docs/ASSESSMENT.md` (7-day horizon, LGA dataset, localization review, difference view).
