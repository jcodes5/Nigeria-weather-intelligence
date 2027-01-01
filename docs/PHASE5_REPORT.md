# Phase 5 report — Release/security gates

Date: 1 January 2027. Repository baseline: `52bfdd0` plus the uncommitted Phase 2–5 working-tree changes. Scope: the remaining P0 release/security gates from `docs/ASSESSMENT.md` §9 item 3 and `docs/RUNBOOK.md` §10 — local-first, **no Azure provisioning, no deployment, no commit/push**. The next unblocked product items (LGA dataset, reviewed translations, observation verification) require external data/reviewers; this phase closes the security/release controls that can be implemented and verified locally.

> Related records: [RELEASE_CHECKLIST.md](RELEASE_CHECKLIST.md), [RUNBOOK.md](RUNBOOK.md) §6/§9/§10, [ARCHITECTURE_DECISIONS.md](ARCHITECTURE_DECISIONS.md) ADR-023, [API.md](API.md), [infra/bicep/README.md](../infra/bicep/README.md), [PHASE4_REPORT.md](PHASE4_REPORT.md).

## 1. Deliverables

| Area | What was added |
| --- | --- |
| API rate limiting | `apps/api/nwi_api/rate_limit.py` with thread-safe in-process `FixedWindowRateLimiter`, `RateLimitMiddleware`, rightmost-trusted `X-Forwarded-For` handling, and `install_rate_limit`. Config: `NWI_RATE_LIMIT_ENABLED` (default false locally), `NWI_RATE_LIMIT_REQUESTS` (300), `NWI_RATE_LIMIT_WINDOW_SECONDS` (60), `NWI_RATE_LIMIT_TRUST_FORWARDED_FOR` (false). Applies to `/api/v1/*`; health, docs, root and OPTIONS exempt. Returns 429 envelope (`rate_limited`) with `Retry-After` and `X-RateLimit-Limit/Remaining/Reset`; allowed responses also carry rate-limit headers. Middleware ordering keeps request-ID/security/CORS headers and request logging on 429 responses. |
| Security headers / HTTPS posture | API response middleware adds `X-Frame-Options: DENY`, `Permissions-Policy` and `Strict-Transport-Security: max-age=31536000` alongside existing `X-Content-Type-Options`/`Referrer-Policy`; Next.js config adds HSTS to web responses. Container Apps ingress supplies HTTPS in Azure; API is internal-ingress only in Bicep. |
| CORS verification | Tests cover allowed origin, denied origin (no `Access-Control-Allow-Origin`), preflight `GET`/`OPTIONS` allowlist and no credentials; Bicep continues to set `NWI_API_CORS_ORIGINS` to the web HTTPS origin. |
| Dependency/image scanning + supply chain | New CI `security` job: `pip-audit --skip-editable` (after local package install) and `npm ci` + `npm audit --audit-level=high`. Docker CI job now runs Trivy HIGH/CRITICAL (ignore-unfixed, os+library) scans on `nwi-api:ci` and `nwi-web:ci` (`aquasecurity/trivy-action@v0.36.0`). Added `.github/dependabot.yml` for pip, npm, Docker and GitHub Actions updates. |
| Least-privilege DB role | `scripts/provision_db_role.py` (idempotent create/update; validates role/password; URL-normalises; revokes schema CREATE and write on `alembic_version`; grants CONNECT/USAGE/DML/sequence + default privileges; no password output/CLI args). Copied into API/worker image by Dockerfile. Bicep adds `job-<base>-db-role-<stage>` and app-role URL secrets; API and pipeline use the app role, while migration/db-role jobs receive the admin URL. Deployment workflow runs migration → db-role → pipeline (role job skipped with `skip_migration` rollback path) and requires new `NWI_APP_DB_PASSWORD` secret. |
| Local backup/restore drill | Executed against Compose PostgreSQL 16 with `pg_dump`/`pg_restore` on disposable databases; documented in `RELEASE_CHECKLIST.md` and verified below. |
| Release/rollback docs | New `docs/RELEASE_CHECKLIST.md`: pre-release gates with local vs Azure-pending status, deploy sequence, application rollback via `image_tag` + flags, pause-ingestion/faulty-product steps, DB/storage recovery, local restore drill, ownership notes. Updated RUNBOOK §6/§9/§10, API docs, README and Bicep README. |

## 2. Verification actually performed (local, 1 January 2027)

| Check | Command/context | Result |
| --- | --- | --- |
| Offline Python suite | `.\.venv\Scripts\python.exe -m pytest -q` | **94 passed, 2 skipped, 1 warning** in 61.47 s (exit 0 final run). Includes 5 new security middleware/CORS/rate-limit tests and 3 DB-role script tests; skips are the env-gated PostgreSQL/Azurite tests; warning is third-party Starlette/httpx deprecation. |
| Frontend unit/type/build | `npm test`, `npm run typecheck`, `NWI_API_INTERNAL_URL=http://127.0.0.1:8001 npm run build` | **27 Vitest tests passed**, typecheck clean, production build success (Next.js 16.5.3). |
| Browser E2E + axe + lab vitals | `NWI_E2E_WEB_PORT=3001 NWI_API_INTERNAL_URL=http://127.0.0.1:8001 npm run test:e2e` | **27 passed (1.7 min)** on the 168 h fixture, including the new security-headers test for pages and proxied API, axe scans, mobile 390 px, reduced motion and lab vitals. |
| Python dependency audit | `.\.venv\Scripts\python.exe -m pip_audit --skip-editable` (`pip-audit 2.10.1`) | No known vulnerabilities found (exit 0); editable local packages skipped by design. |
| npm dependency audit | `npm audit --audit-level=high` in `apps/web` | 0 vulnerabilities (prod/dev/optional reported total 0). |
| DB role provisioning (live PostgreSQL 16) | Started Compose `postgres` only on host port 5433; created `nwi_role_test` with Alembic head; ran `scripts/provision_db_role.py` (`NWI_APP_DB_ROLE=nwi_role_test_app`, `NWI_APP_DB_PASSWORD=...`); tested app role; dry-run; dropped test DB/role. | Exit 0: `action: created`; role privileges `CONNECT=t`, schema `USAGE=t`, schema `CREATE=f`, table DML `t`, `alembic_version` write `f`; `CREATE TABLE` denied; `UPDATE alembic_version` denied; test `INSERT` + `ROLLBACK` succeeded; `--dry-run` printed plan without password. |
| Local backup/restore drill | Disposable `nwi_backup_drill` + restored DB on Compose PostgreSQL 16; `alembic upgrade head`; marker row; `pg_dump --format=custom`; `pg_restore --no-owner --no-privileges`; query + `alembic current`; dropped DBs. | Dump/restore exit 0; restored 9 tables, `alembic_version` `1d2e482d300c (head)`, marker row present. |
| Bicep templates | Bicep CLI `0.50.24` build `foundation.bicep` and `apps.bicep` | Both exit 0, no diagnostics (apps includes db-role job, app role secrets, rate-limit env). |
| Workflows | PyYAML parse + Git Bash `bash -n` on every `run:` block for `deploy-azure.yml` and `ci.yml` | Both YAML/steps parse; 0 shell syntax errors. |
| Dockerfile copy | Reviewed + `scripts/provision_db_role.py` included in root image context; actual image rebuild not performed this phase. | **Not built/run** in Docker for Phase 5 (CI builds fresh images; Phase 2 images predate the script and HSTS/rate-limit code). |

### Lab web vitals (Phase 5 7-day fixture)

Final E2E run's `apps/web/test-results/vitals.json` (lab guardrails only; not production capacity/field data):

| Route | LCP (ms) | CLS | TTFB (ms) | DCL (ms) | Load (ms) | Requests | Transfer (bytes) | JS transfer (bytes) |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| `/` | 472 | 0.0525 | 7 | 271 | 350 | 36 | 1,093,032 | 844,345 |
| `/forecast` | 256 | 0.0247 | 11 | 50 | 259 | 30 | 608,132 | 570,060 |
| `/maps` | 268 | 0.0001 | 9 | 47 | 269 | 34 | 714,639 | 466,891 |
| `/models` | 260 | 0 | 7 | 182 | 252 | 28 | 228,288 | 192,606 |
| `/data` | 340 | 0.0063 | 9 | 48 | 330 | 29 | 225,931 | 192,606 |

## 3. Design notes / limitations

- **Rate limiting is single-replica and local-default-off.** It is enabled by Bicep for the API Container App (`300 req/60 s`, trust rightmost `X-Forwarded-For`), but the store lives in process memory. Scaling API replicas above one requires a shared store (Redis or similar) or edge-level limiting. The local/E2E/load-probe defaults keep it disabled to preserve existing local QA; production templates enable it.
- **Trusted proxy IP caveat:** Next.js rewrites preserve incoming `X-Forwarded-For`; Container Apps ingress appends/provides the trusted client IP. The limiter uses the rightmost entry only when `NWI_RATE_LIMIT_TRUST_FORWARDED_FOR=true`; verify the observed key in Container Apps logs after deployment before relying on per-client fairness.
- **HSTS** is sent by both apps app unconditionally; browsers ignore HSTS over plain HTTP (local dev), while Container Apps terminates TLS in Azure. Custom domain/WAF remain pending.
- **DB role:** the migration job still needs admin privileges; the app role is provisioned after migration and cannot CREATE schema objects or alter `alembic_version`. Default privileges are attached to the admin role used by migrations; if migrations are ever run by another role, re-run `provision_db_role.py` or adjust default privileges. The script connects to the database in the admin URL and grants only in `public`.
- **CI scanning** jobs (`security`, Trivy in `docker`, Dependabot) are written and locally equivalent dependency audits pass, but they have not executed on GitHub; Trivy image scans were not run locally and may surface base-image findings when CI first runs.
- **Azure Key Vault/private networking** remain production gaps; Bicep still passes DB passwords as secure deployment parameters stored as Container Apps secrets.

## 4. Not verified / next steps

1. Run GitHub Actions on GitHub (CI jobs including `security`, Trivy, Bicep validation, E2E) and resolve any runner-only findings. First Trivy run may require base-image updates or documented exceptions.
2. Rebuild the Docker images with Phase 5 code/script and re-run the Compose stack (including 168 h worker) to verify the containerised app-role/script/headers path. Docker Compose remains local-dev admin credentials.
3. When Azure deployment is approved: configure `NWI_APP_DB_PASSWORD`, verify migration → db-role → pipeline ordering, rate-limit behavior/trusted IPs, HSTS/CORS through Container Apps, Log Analytics alerts and an Azure PostgreSQL PITR restore drill; move secrets to Key Vault and add VNet/private endpoints.
4. Remaining product phases: LGA dataset/licence, reviewed translations, observations/verification, difference view/professional depth, official alerts; multi-replica shared rate-limit store/cache if API scales beyond one replica.
