# Release checklist and rollback guide

This is the release/rollback gate for NWI. It applies to local releases now and
to the Azure Integration/staging/production stages once provisioning is
approved. Checkbox states reflect what has been verified locally; anything
marked **Azure pending** has not been exercised in Azure.

## 1. Pre-release gates

### Code and automated checks
- [x] Offline Python suite passes (`pytest -q`: **94 passed, 2 env-gated skips**
      at Phase 5 verification; see `PHASE5_REPORT.md`).
- [x] Frontend unit tests, typecheck and production build pass
      (`npm test`, `npm run typecheck`, `npm run build`).
- [x] Playwright E2E, axe accessibility, mobile 390 px and lab vitals pass
      against the deterministic 168 h fixture (`npm run test:e2e`).
- [x] Bicep templates compile (`foundation.bicep`, `apps.bicep`) and workflow
      shell blocks parse.
- [ ] GitHub Actions CI has executed on GitHub (written locally; **Azure/GitHub
      pending**).
- [ ] Docker Compose stack re-run with the default 168 h horizon and Phase 5
      image (Phase 2 Compose run was 48 h; **local pending**).

### Security gates
- [x] API rate limiting implemented (`/api/v1/*`, health and docs exempt;
      fixed-window, 429 envelope with `Retry-After` and `X-RateLimit-*`).
      Enabled by Bicep for the API container; **single-replica in-process store**
      — use a shared store (e.g. Redis) before scaling API replicas.
- [x] Security headers: `X-Content-Type-Options`, `Referrer-Policy`,
      `X-Frame-Options`, `Permissions-Policy`, `Strict-Transport-Security` on web
      and API responses; Container Apps ingress supplies HTTPS; API has internal
      ingress only in Bicep. Custom domain/WAF remain **Azure pending**.
- [x] CORS restricted via `NWI_API_CORS_ORIGINS`; Bicep sets it to the web
      HTTPS origin; tests cover allowed/denied origins and preflight methods.
- [x] Dependencies audited locally: `pip-audit --skip-editable` (no known
      vulnerabilities) and `npm audit --audit-level=high` (0 vulnerabilities).
      CI adds a `security` job and Trivy image scans in the `docker` job;
      **GitHub pending**.
- [x] Least-privilege PostgreSQL role script (`scripts/provision_db_role.py`):
      creates/updates a login role with CONNECT, schema USAGE, table/sequence
      DML, revokes CREATE on public and write access to `alembic_version`.
      Verified against local Compose PostgreSQL 16 (role could SELECT/DML,
      could not CREATE TABLE or UPDATE `alembic_version`). Bicep adds a manual
      `job-*-db-role-*` job and the workflow runs it after migrations; API and
      pipeline jobs use the app role while only migrations/role provisioning use
      the admin URL. **Azure pending**.
- [ ] Secrets in Key Vault: database/role passwords are currently Bicep secure
      parameters stored as Container Apps secrets, not Key Vault references.
      **Production gap.**
- [ ] VNet/private endpoints and removal of the PostgreSQL public
      `AllowAzureServices` firewall rule. **Production gap.**
- [x] Structured logs avoid secrets; request IDs and status codes are logged;
      `/api/v1/health` reports DB/storage/freshness.

### Data and product checks
- [x] Provider validation is enforced before publish (GRIB integrity, variables,
      units, grid, init/valid times, expected native steps).
- [x] Forecasts are clearly labelled as model output, not observations; no
      accuracy claims; stale/delayed/incomplete data labelled.
- [x] 7-day horizon verified live (GFS 137 steps / ECMWF 53 steps) with
      mixed-cadence gaps explicit; missing values remain `null`.
- [x] ECMWF 6-hourly late steps have no `precipitation_3h`; daily precipitation
      totals stay `null` unless native intervals exactly tile a WAT day.
- [ ] LGA boundaries, reviewed translations, observations/verification,
      official alerts and difference view remain future product phases.

### Deployment and observability gates (before public launch)
- [ ] Azure Integration deployment, smoke test, rollback and alert firing
      exercised (**Azure pending**; Bicep for API 5xx, action group, budget
      alerts and Log Analytics is prepared).
- [ ] Stale-data/provider-failure/pipeline-job-failure alerts configured and
      tested (**Azure pending**).
- [ ] PostgreSQL backup/restore drill performed in Azure (**Azure pending**;
      local `pg_dump`/`pg_restore` drill completed in Phase 5).
- [ ] Budget amount/region/ownership confirmed in the Azure subscription.
- [ ] Custom domain/TLS and WAF decision recorded.

## 2. Release sequence

1. Confirm the checklist gates above and record any accepted exceptions.
2. Run local verification: `pytest -q`, `npm test`, `npm run typecheck`,
   `npm run build`, `npm run test:e2e` (fixture API), Bicep build.
3. If deploying: build immutable images tagged with the 12-character Git SHA;
   deploy infrastructure/schema first (`foundation.bicep` → images →
   `apps.bicep` → migration job → DB role job → pipeline job → smoke check).
4. Run `scripts/smoke_check.py --base-url <web-origin> --wait-seconds 300`.
   It checks pages, health, fresh published GFS and ECMWF runs, models,
   location search, point forecast, map frames and comparison.
5. Publish only validated runs; never manually mark a `FAILED` run as
   `PUBLISHED`. Previous good cycles remain served and age-labelled.

## 3. Rollback procedure

### Application rollback (API/web/jobs)
- Images are tagged with the Git SHA and retained in ACR. Dispatch the **Deploy
  Azure integration** workflow with:
  - `image_tag=<previous-sha12>`
  - `skip_migration=true` (schema should already be compatible)
  - `skip_pipeline_run=true` (preserve last known-good processed data)
- Verify with the smoke check and `/api/v1/health`.
- Alternatively redeploy `apps.bicep` with the previous image references; do not
  revert the database schema destructively. Keep migrations
  backwards-compatible with the previous app image.
- If schema rollback is unavoidable, use a reviewed Alembic downgrade with a
  backup available first; never edit `alembic_version` manually.

### Pause ingestion / disable a faulty product
- Stop active pipeline executions with the Container Apps job stop command;
  disable the schedule trigger in the deployment/portal if a longer pause is
  needed. The PostgreSQL advisory lock prevents overlapping runs.
- Do not delete the last published run. If a model produces a bad product,
  stop ingestion for that model and keep the previous published cycle served
  with its freshness label; investigate validation/error records.
- To retire a faulty published cycle after a fix, publish a new validated cycle
  (it supersedes the old one) or let retention expire superseded runs; never
  delete artifacts out from under a `PUBLISHED` row.

### Database/storage incident
- Local: stop writes, copy `data/nwi.db` (and WAL if present), restore, verify
  `alembic current`, `/api/v1/health` and smoke queries.
- PostgreSQL: use managed backup/PITR or `pg_dump`/`pg_restore`; restore into a
  new database/server first, point the app at it with the least-privilege role,
  then verify migrations, row counts, health and smoke queries.
- Storage: artifacts are immutable per run; if a processed artifact is missing,
  keep the DB row for audit and re-process from raw GRIB (`nwi-process`) or
  re-ingest with `--force` after provider recovery.

## 4. Local backup/restore drill (verified in Phase 5)

The drill was executed against the Compose PostgreSQL 16 service on the host
port 5433:

1. Create disposable database `nwi_backup_drill`, run
   `alembic upgrade head`, insert a marker row in `data_sources`.
2. `pg_dump -U nwi -d nwi_backup_drill --format=custom --file=/tmp/nwi_drill.dump`
   inside the `postgres` container.
3. Create database `nwi_backup_drill_restored` and
   `pg_restore -U nwi -d nwi_backup_drill_restored --no-owner --no-privileges /tmp/nwi_drill.dump`.
4. Verify: 9 tables (8 application tables + `alembic_version`), version
   `1d2e482d300c (head)`, marker row present; then drop both drill databases.

Result: dump/restore exit 0 and all checks passed. See `PHASE5_REPORT.md`.
Azure PostgreSQL PITR/restore is still pending until cloud deployment is
approved.

## 5. Ownership and communication
- Release owner: repository owner / designated maintainer (single-maintainer
  project at present).
- Before public launch, assign incident ownership and an on-call contact for
  stale data, pipeline failures, storage/database incidents and budget alerts.
