# Phase 11 final verification report

**Run date:** 27 November 2026  
**Scope:** Final verification only. No application implementation was rebuilt.

## Final status

**PHASE 11 COMPLETE — functional implementation, distributed infrastructure, account security, backup restoration, and local verification completed; public deployment pending authorization.**

This closure used only the local Docker Desktop stack. No production endpoint, production database, paid service, public deployment, or real email was used. No existing database or Docker volume was reset.

## Local runtime

Docker Desktop was initially unavailable in the restricted shell. The supported Docker Desktop CLI restored the engine; `docker info` and Compose status then succeeded. A cryptographically random `LOCAL_JWT_SECRET_KEY` was generated into a shell variable only for Compose interpolation and was not printed or persisted. Existing services were already present and were left running.

- API `/ready`: `ready`.
- Redis: `PONG`.
- PostGIS: 3.5; existing schema head `0005_account`.
- Mailpit API: reachable on loopback; account integration delivered only to Mailpit.

## Regression results

Final combined run: **206 collected; 189 passed; 0 failed; 0 errors; 9 skipped; 8 explicitly deselected; process exit code 0.** The JUnit report contains 198 selected cases (189 passed, 9 skipped); pytest reports the other eight as deselected.

The run enabled:

- The loopback account lifecycle integration against the running API and Mailpit.
- Real Redis environment-cache and distributed-navigation integrations on isolated Redis DB 1.
- Read-only local PostGIS readiness checks.
- Synthetic environmental persistence and PostGIS dataset persistence/rollback checks.

The nine skips were seven bounded provider/OpenAQ cases still marked opt-in in the combined suite, a read-only Connaught Place snapshot check because this database has no active Connaught Place dataset, and the navigation HTTP test requiring both database and live forecast-provider flags. Bounded live environmental checks were run separately: **6 passed, 1 skipped, 1 deselected; exit code 0**. OpenAQ skipped because its provider/key was not configured; no provider load test was run.

Eight cases were explicitly deselected from the combined run:

- Four `tests/test_auth_live.py` cases require email delivery from their host-side test server. Compose intentionally does not publish Mailpit SMTP to the host; the real account flow was instead verified through the loopback API/Mailpit integration, which passed.
- Two risk and two routing checks require Connaught Place datasets/snapshots absent from the active local database. The current local database reported zero active Connaught Place datasets and zero associated risk snapshots. Previously verified routing and navigation workload artifacts remain preserved.

The final machine-readable test report is `.pytest-phase11-final-regression.xml`. The separate live-provider report is `.pytest-phase11-env-live.xml`; the focused PostGIS report is `.pytest-phase11-postgis-checks.xml`.

Earlier exploratory results are retained for transparency:

- The first pytest invocation set `PYTEST_DISABLE_PLUGIN_AUTOLOAD=0`; pytest treats any nonempty value as enabled, so async plugins did not load. That invalid harness run reported 100 passed, 90 failed, 8 skipped, and 8 errors (exit 1); its JUnit artifact is `.pytest-phase11-live-regression.xml`.
- Enabling every opt-in database case before checking fixture availability reported 181 passed, 16 failed, and 9 skipped (exit 1). Failures came from host-side registration with the intentionally disabled email backend, shared limiter state, and missing Connaught Place fixtures. A focused DB run reported 4 passed and 4 failed (exit 1) because those auth tests require email delivery unavailable to host-side tests. The account HTTP/Mailpit integration passed in the corrected combined run.

The corrected combined run above isolates Redis integration and records only applicable checks. No failure was hidden or rewritten as a pass.

## Backup and restore

The disposable restore drill **passed**. The reproducible runner is `scripts/phase11_backup_restore_check.py`; its sanitized evidence is `data/raw/production-phase11-final/backup_restore.json`.

- Two collision-checked random database names were created on local PostGIS: source from `template_postgis`, target from pristine `template0`.
- Existing Alembic migrations were applied only to the new source through `0005_account`.
- Synthetic user, preference, session, refresh-token, account-token, and PostGIS polygon rows were inserted.
- A custom-format `pg_dump` was restored to the separate target.
- Source and target both reported Alembic `0005_account`, identical inventories of 16 public tables, and matching synthetic counts `1|1|1|1|1|1`.
- Restored PostGIS reported version 3.5; a point query worked and the synthetic polygon area was positive.
- Every recorded command returned exit code 0. Only the two databases created for the drill and its temporary dump were removed; cleanup succeeded.

## Dependency and code checks

- `pip-audit -r requirements.txt`: **exit 0**, 50 dependencies audited, 0 known vulnerabilities. Machine-readable result: `data/raw/production-phase11-final/pip_audit.json`.
- Ruff lint: passed.
- Ruff formatting: passed (129 files formatted).
- `pip check`: passed, no broken requirements.
- Credential-pattern scan: passed; no common credential patterns found.
- Alembic consistency: `0005_account (head)`.
- `git diff --check`: passed.

## Preserved workload evidence

Earlier sanitized evidence remains under `data/raw/production-phase11-final/`:

- `route_load.json`: 3/3, 4/4, and 4/4 HTTP 200 at concurrency 1, 5, and 10.
- `navigation_load.json`: create, GPS update, reroute, and cross-worker fetch passed; route revision advanced 1→2; 11/11 navigation reads returned HTTP 200.
- `account_lifecycle.json`: verification and recovery passed through local Mailpit; concurrent one-time token use returned 204/400; old access/refresh sessions were revoked; no external email was sent. This is previously generated evidence, not the final test run.

These bounded local workloads are not production capacity claims.

## Remaining launch gates

Public launch still requires authorization and target-runtime review: a real TLS email provider, secret management, Redis TLS/ACL and ephemeral-key backup exclusions, monitoring, trusted-proxy policy, approved recovery targets, and any desired Connaught Place fixture-specific regression run. No public deployment was performed.

Cleanup note: the source/target databases and dump created by the backup drill were removed successfully. Windows denied removal of the exact pytest temporary directories and `.pip-audit-cache` created for these checks (`.pytest-phase11-combined-tmp`, `.pytest-phase11-final-tmp`, `.pytest-phase11-live-tmp`, `.pytest-phase11-live-tmp2`, and `.pip-audit-cache`); they remain in the workspace. The JUnit and sanitized evidence files are separate and preserved.
