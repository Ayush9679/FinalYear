"""Run a disposable local PostGIS backup/restore drill and write sanitized evidence."""

from __future__ import annotations

import json
import re
import secrets
import subprocess
import sys
from datetime import UTC, datetime
from pathlib import Path
from urllib.parse import quote

ROOT = Path(__file__).resolve().parents[1]
EVIDENCE = ROOT / "data/raw/production-phase11-final/backup_restore.json"
CONTAINER = "finalyear-postgis-1"
API_CONTAINER = "finalyear-api-1"
USER = "econav"


def docker(*args: str, password: str | None = None) -> list[str]:
    command = ["docker", "--context", "desktop-linux", "exec"]
    if password is not None:
        command += ["-e", f"PGPASSWORD={password}"]
    return command + [CONTAINER, *args]


def main() -> int:
    compose = (ROOT / "docker-compose.yml").read_text(encoding="utf-8")
    match = re.search(r"POSTGRES_PASSWORD:\s*(\S+)", compose)
    if not match:
        raise RuntimeError("Local Compose Postgres password setting was not found.")
    password = match.group(1)

    suffix = secrets.token_hex(6)
    source = f"phase11_closure_src_{suffix}"
    target = f"phase11_closure_dst_{suffix}"
    dump = f"/tmp/phase11_closure_{suffix}.dump"
    email = f"phase11-closure-{suffix}@example.invalid"
    study = f"phase11-closure-{suffix}"
    created: set[str] = set()
    dump_created = False
    steps: list[dict[str, object]] = []
    result: dict[str, object] = {
        "run_at_utc": datetime.now(UTC).isoformat(),
        "environment": "local_disposable_postgis",
        "production_contacted": False,
        "real_email_sent": False,
        "source_database": source,
        "target_database": target,
        "commands": steps,
        "verification": {},
    }

    def run_step(name: str, display: str, args: list[str], *, expect_output: bool = False) -> str:
        completed = subprocess.run(args, capture_output=True, text=True, check=False, timeout=120)
        steps.append({"step": name, "command": display, "exit_code": completed.returncode})
        if completed.returncode:
            diagnostic = completed.stderr.strip() or completed.stdout.strip()
            diagnostic = re.sub(
                r"(?i)(postgres(?:ql)?(?:\+\w+)?://)[^@\s]+@",
                r"\1<redacted>@",
                diagnostic,
            )
            diagnostic = re.sub(
                r"(?i)(PGPASSWORD=|password[=:]\s*)\S+", r"\1<redacted>", diagnostic
            )
            raise RuntimeError(
                f"{name} failed with exit code {completed.returncode}: {diagnostic[:500]}"
            )
        output = completed.stdout.strip()
        if expect_output and not output:
            raise RuntimeError(f"{name} returned no verification output.")
        return output

    verification: dict[str, object] = {}
    failure: str | None = None
    try:
        names = run_step(
            "preflight_database_names",
            "docker exec <local-postgis> psql -U econav -d postgres -Atc <database-name-query>",
            docker("psql", "-U", USER, "-d", "postgres", "-Atc", "select datname from pg_database"),
            expect_output=True,
        ).splitlines()
        if source in names or target in names:
            raise RuntimeError("Random disposable database name collision.")

        run_step(
            "create_source",
            f"docker exec <local-postgis> createdb -T template_postgis -U {USER} {source}",
            docker("createdb", "-T", "template_postgis", "-U", USER, source),
        )
        created.add(source)
        run_step(
            "create_target",
            f"docker exec <local-postgis> createdb -T template0 -U {USER} {target}",
            docker("createdb", "-T", "template0", "-U", USER, target),
        )
        created.add(target)

        migration_url = (
            f"postgresql://{USER}:{quote(password, safe='')}@127.0.0.1:55432/{source}"
            "?sslmode=disable"
        )
        migration_env = dict(__import__("os").environ)
        migration_env.update(
            {
                "ENVIRONMENT": "development",
                "DATABASE_URL": "postgresql://econav:unused@protected-placeholder.invalid/econav?sslmode=verify-full",
                "DATABASE_URL_DIRECT": "postgresql://econav:unused@protected-placeholder.invalid/econav?sslmode=verify-full",
                "MIGRATION_DATABASE_URL": migration_url,
            }
        )
        migration = subprocess.run(
            [sys.executable, "-m", "alembic", "upgrade", "head"],
            cwd=ROOT,
            env=migration_env,
            capture_output=True,
            text=True,
            check=False,
            timeout=120,
        )
        steps.append(
            {
                "step": "upgrade_source_to_head",
                "command": f"python -m alembic upgrade head (MIGRATION_DATABASE_URL -> loopback disposable database {source})",
                "exit_code": migration.returncode,
            }
        )
        if migration.returncode:
            diagnostic = migration.stderr.strip() or migration.stdout.strip()
            diagnostic = re.sub(
                r"(?i)(postgres(?:ql)?(?:\+\w+)?://)[^@\s]+@",
                r"\1<redacted>@",
                diagnostic,
            )
            diagnostic = re.sub(r"(?i)(password[=:]\s*)\S+", r"\1<redacted>", diagnostic)
            raise RuntimeError(
                f"upgrade_source_to_head failed with exit code {migration.returncode}: "
                f"{diagnostic[:500]}"
            )

        sql = (
            "BEGIN; "
            f"INSERT INTO geospatial_study_areas(slug,name) VALUES ('{study}','Synthetic Phase 11 restore check'); "
            "INSERT INTO users(id,email,full_name,password_hash) VALUES "
            f"('00000000-0000-4000-8000-0000000000a1','{email}','Synthetic Restore Check','synthetic-not-a-login-credential'); "
            "INSERT INTO user_preferences(user_id) VALUES ('00000000-0000-4000-8000-0000000000a1'); "
            "INSERT INTO auth_sessions(id,user_id,created_at,last_used_at,expires_at) VALUES "
            "('00000000-0000-4000-8000-0000000000a2','00000000-0000-4000-8000-0000000000a1',now(),now(),now()+interval '1 day'); "
            "INSERT INTO refresh_tokens(id,session_id,token_hash,expires_at) VALUES "
            "('00000000-0000-4000-8000-0000000000a3','00000000-0000-4000-8000-0000000000a2',repeat('a',64),now()+interval '1 day'); "
            "INSERT INTO account_tokens(id,user_id,purpose,token_hash,expires_at) VALUES "
            "('00000000-0000-4000-8000-0000000000a4','00000000-0000-4000-8000-0000000000a1','verify_email',repeat('b',64),now()+interval '1 day'); "
            "INSERT INTO geospatial_datasets(id,study_slug,boundary,active,manifest) VALUES "
            f"(repeat('c',64),'{study}',ST_GeomFromText('POLYGON((77.2 28.6,77.21 28.6,77.21 28.61,77.2 28.61,77.2 28.6))',4326),true,"
            "jsonb_build_object('source','synthetic_phase11_backup_restore','synthetic',true)); COMMIT"
        )
        run_step(
            "insert_synthetic_records",
            f"docker exec <local-postgis> psql -v ON_ERROR_STOP=1 -U {USER} -d {source} -c <synthetic-account-and-PostGIS-rows>",
            docker(
                "psql",
                "-v",
                "ON_ERROR_STOP=1",
                "-U",
                USER,
                "-d",
                source,
                "-c",
                sql,
                password=password,
            ),
        )
        run_step(
            "create_custom_dump",
            f"docker exec <local-postgis> pg_dump -U {USER} -Fc --no-owner --file {dump} --dbname {source}",
            docker(
                "pg_dump",
                "-U",
                USER,
                "-Fc",
                "--no-owner",
                "--file",
                dump,
                "--dbname",
                source,
                password=password,
            ),
        )
        dump_created = True
        run_step(
            "restore_target",
            f"docker exec <local-postgis> pg_restore -U {USER} --no-owner --dbname {target} {dump}",
            docker(
                "pg_restore", "-U", USER, "--no-owner", "--dbname", target, dump, password=password
            ),
        )

        counts_sql = (
            f"SELECT (SELECT count(*) FROM users WHERE email='{email}'),"
            "(SELECT count(*) FROM user_preferences WHERE user_id='00000000-0000-4000-8000-0000000000a1'),"
            "(SELECT count(*) FROM auth_sessions WHERE id='00000000-0000-4000-8000-0000000000a2'),"
            "(SELECT count(*) FROM refresh_tokens WHERE id='00000000-0000-4000-8000-0000000000a3'),"
            "(SELECT count(*) FROM account_tokens WHERE id='00000000-0000-4000-8000-0000000000a4'),"
            "(SELECT count(*) FROM geospatial_datasets WHERE id=repeat('c',64))"
        )
        source_counts = run_step(
            "source_record_counts",
            f"docker exec <local-postgis> psql -U {USER} -d {source} -Atc <synthetic-row-counts>",
            docker("psql", "-U", USER, "-d", source, "-Atc", counts_sql, password=password),
            expect_output=True,
        )
        target_counts = run_step(
            "restored_record_counts",
            f"docker exec <local-postgis> psql -U {USER} -d {target} -Atc <synthetic-row-counts>",
            docker("psql", "-U", USER, "-d", target, "-Atc", counts_sql, password=password),
            expect_output=True,
        )

        table_sql = "SELECT string_agg(table_name,',' ORDER BY table_name) FROM information_schema.tables WHERE table_schema='public' AND table_type='BASE TABLE'"
        source_tables = run_step(
            "source_schema_tables",
            f"docker exec <local-postgis> psql -U {USER} -d {source} -Atc <public-table-inventory>",
            docker("psql", "-U", USER, "-d", source, "-Atc", table_sql),
            expect_output=True,
        )
        target_tables = run_step(
            "target_schema_tables",
            f"docker exec <local-postgis> psql -U {USER} -d {target} -Atc <public-table-inventory>",
            docker("psql", "-U", USER, "-d", target, "-Atc", table_sql),
            expect_output=True,
        )
        source_revision = run_step(
            "source_revision",
            f"docker exec <local-postgis> psql -U {USER} -d {source} -Atc <alembic-revision-query>",
            docker(
                "psql", "-U", USER, "-d", source, "-Atc", "select version_num from alembic_version"
            ),
            expect_output=True,
        )
        target_revision = run_step(
            "target_revision",
            f"docker exec <local-postgis> psql -U {USER} -d {target} -Atc <alembic-revision-query>",
            docker(
                "psql", "-U", USER, "-d", target, "-Atc", "select version_num from alembic_version"
            ),
            expect_output=True,
        )
        spatial = run_step(
            "restored_postgis_query",
            f"docker exec <local-postgis> psql -U {USER} -d {target} -Atc <PostGIS-version-point-area-query>",
            docker(
                "psql",
                "-U",
                USER,
                "-d",
                target,
                "-Atc",
                "SELECT postgis_version(),ST_AsText(ST_PointOnSurface(boundary)),(ST_Area(boundary::geography)>0)::text "
                f"FROM geospatial_datasets WHERE study_slug='{study}'",
            ),
            expect_output=True,
        )
        dump_catalog = run_step(
            "dump_catalog",
            f"docker exec <local-postgis> pg_restore -U {USER} --list {dump}",
            docker("pg_restore", "-U", USER, "--list", dump, password=password),
            expect_output=True,
        )

        verification.update(
            {
                "source_revision": source_revision,
                "target_revision": target_revision,
                "source_at_0005_account": source_revision == "0005_account",
                "target_at_0005_account": target_revision == "0005_account",
                "schema_table_inventory_matches": source_tables == target_tables,
                "public_table_count": len(source_tables.split(",")),
                "source_synthetic_counts": source_counts,
                "restored_synthetic_counts": target_counts,
                "synthetic_records_match": source_counts == target_counts == "1|1|1|1|1|1",
                "restored_postgis_query": spatial,
                "restored_polygon_area_positive": spatial.endswith("|true"),
                "custom_dump_nonempty": "TABLE DATA" in dump_catalog,
            }
        )
        if not all(
            [
                verification["source_at_0005_account"],
                verification["target_at_0005_account"],
                verification["schema_table_inventory_matches"],
                verification["synthetic_records_match"],
                verification["restored_polygon_area_positive"],
                verification["custom_dump_nonempty"],
            ]
        ):
            raise RuntimeError("One or more source/restore assertions failed.")
    except Exception as exc:  # evidence records only a sanitized failure summary
        failure = str(exc)
    finally:
        cleanup_ok = True
        for database in (source, target):
            if database in created:
                try:
                    run_step(
                        f"cleanup_{'source' if database == source else 'target'}",
                        f"docker exec <local-postgis> dropdb -U {USER} {database}",
                        docker("dropdb", "-U", USER, "--if-exists", database),
                    )
                except Exception as exc:
                    cleanup_ok = False
                    failure = failure or str(exc)
        if dump_created:
            try:
                run_step(
                    "cleanup_dump",
                    f"docker exec <local-postgis> rm -f {dump}",
                    ["docker", "--context", "desktop-linux", "exec", CONTAINER, "rm", "-f", dump],
                )
            except Exception as exc:
                cleanup_ok = False
                failure = failure or str(exc)

    result["verification"] = verification
    result["success"] = failure is None and cleanup_ok
    result["failure"] = failure
    result["cleanup_completed"] = cleanup_ok and len(created) == 2 and dump_created
    EVIDENCE.parent.mkdir(parents=True, exist_ok=True)
    EVIDENCE.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    print(f"BACKUP_RESTORE_SUCCESS={result['success']}")
    print(f"CLEANUP_COMPLETED={result['cleanup_completed']}")
    print(f"EVIDENCE={EVIDENCE.relative_to(ROOT)}")
    if failure:
        print(f"BACKUP_RESTORE_FAILURE={failure}")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
