#!/usr/bin/env python3
"""Provision the least-privilege PostgreSQL role used by NWI API/pipeline jobs.

The administrator connection (``NWI_DATABASE_URL``) is used only for migrations
and this provisioning step. The application role receives CONNECT/USAGE and
DML on existing tables/sequences plus default privileges for future tables; it
does not receive CREATE on the public schema or role/database administration.

Environment:
    NWI_DATABASE_URL       PostgreSQL admin URL (postgresql+psycopg://...)
    NWI_APP_DB_ROLE        Application role name (default: nwi_app)
    NWI_APP_DB_PASSWORD    Application role password (required unless --dry-run)

The script is idempotent: an existing role is updated with the supplied
password and privileges. Passwords are never printed or passed as CLI args.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys

ROLE_RE = re.compile(r"^[a-z_][a-z0-9_]{0,62}$")
RESERVED_ROLES = {"postgres", "public", "none", "current_user", "session_user"}

GRANT_SUMMARY = [
    "CONNECT on current database",
    "USAGE on schema public (CREATE revoked)",
    "SELECT, INSERT, UPDATE, DELETE on all tables in schema public (alembic_version write revoked)",
    "USAGE, SELECT on all sequences in schema public",
    "default table/sequence privileges for objects created by the admin role",
]


def validate_role_name(role: str) -> str:
    value = (role or "").strip()
    if not ROLE_RE.match(value) or value.startswith("pg_") or value in RESERVED_ROLES:
        raise ValueError(
            "Role name must match ^[a-z_][a-z0-9_]{0,62}$ and must not be reserved or start with pg_"
        )
    return value


def validate_password(password: str | None) -> str:
    if password is None or len(password) < 12:
        raise ValueError("NWI_APP_DB_PASSWORD must be provided and at least 12 characters")
    return password


def psycopg_url(database_url: str) -> str:
    normalized = database_url.strip()
    if normalized.startswith("postgresql+psycopg://"):
        return "postgresql://" + normalized[len("postgresql+psycopg://"):]
    if normalized.startswith("postgres://"):
        return "postgresql://" + normalized[len("postgres://"):]
    if normalized.startswith("postgresql://"):
        return normalized
    raise ValueError(
        "NWI_DATABASE_URL must be a PostgreSQL URL (postgresql:// or postgresql+psycopg://)"
    )


def provision(admin_url: str, role: str, password: str) -> dict:
    try:
        import psycopg
        from psycopg import sql
    except ImportError as exc:  # pragma: no cover - depends on optional extra
        raise RuntimeError(
            "psycopg is required; install nwi-core[postgres] or nwi-core[all]"
        ) from exc

    connection = psycopg.connect(psycopg_url(admin_url), autocommit=True)
    try:
        with connection.cursor() as cursor:
            cursor.execute("SELECT current_database()")
            database = cursor.fetchone()[0]
            cursor.execute("SELECT 1 FROM pg_roles WHERE rolname = %s", (role,))
            exists = cursor.fetchone() is not None
            if exists:
                cursor.execute(
                    sql.SQL(
                        "ALTER ROLE {} WITH LOGIN PASSWORD {} NOSUPERUSER NOCREATEDB "
                        "NOCREATEROLE NOREPLICATION"
                    ).format(sql.Identifier(role), sql.Literal(password))
                )
                action = "updated"
            else:
                cursor.execute(
                    sql.SQL(
                        "CREATE ROLE {} WITH LOGIN PASSWORD {} NOSUPERUSER NOCREATEDB "
                        "NOCREATEROLE NOREPLICATION"
                    ).format(sql.Identifier(role), sql.Literal(password))
                )
                action = "created"

            statements = [
                sql.SQL("GRANT CONNECT ON DATABASE {} TO {}").format(
                    sql.Identifier(database), sql.Identifier(role)
                ),
                sql.SQL("GRANT USAGE ON SCHEMA public TO {}").format(sql.Identifier(role)),
                sql.SQL("REVOKE CREATE ON SCHEMA public FROM {}").format(sql.Identifier(role)),
                sql.SQL(
                    "GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public TO {}"
                ).format(sql.Identifier(role)),
                sql.SQL(
                    "GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA public TO {}"
                ).format(sql.Identifier(role)),
                sql.SQL(
                    "ALTER DEFAULT PRIVILEGES IN SCHEMA public "
                    "GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO {}"
                ).format(sql.Identifier(role)),
                sql.SQL(
                    "ALTER DEFAULT PRIVILEGES IN SCHEMA public "
                    "GRANT USAGE, SELECT ON SEQUENCES TO {}"
                ).format(sql.Identifier(role)),
            ]
            for statement in statements:
                cursor.execute(statement)
            # Migrations remain admin-only: the app role must not alter Alembic state.
            cursor.execute("SELECT to_regclass('public.alembic_version')")
            if cursor.fetchone()[0] is not None:
                cursor.execute(
                    sql.SQL(
                        "REVOKE INSERT, UPDATE, DELETE ON TABLE alembic_version FROM {}"
                    ).format(sql.Identifier(role))
                )
    finally:
        connection.close()
    return {
        "status": "ok",
        "action": action,
        "role": role,
        "database": database,
        "privileges": GRANT_SUMMARY,
    }


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Provision the NWI least-privilege PostgreSQL role")
    parser.add_argument("--role", default=os.environ.get("NWI_APP_DB_ROLE", "nwi_app"))
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Validate settings and print the plan without changing PostgreSQL",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    try:
        role = validate_role_name(args.role)
    except ValueError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    if args.dry_run:
        print(
            json.dumps(
                {
                    "status": "dry_run",
                    "role": role,
                    "privileges": GRANT_SUMMARY,
                },
                indent=2,
            )
        )
        return 0
    database_url = os.environ.get("NWI_DATABASE_URL", "")
    if not database_url:
        print("error: NWI_DATABASE_URL is required", file=sys.stderr)
        return 2
    try:
        password = validate_password(os.environ.get("NWI_APP_DB_PASSWORD"))
        result = provision(database_url, role, password)
    except (ValueError, RuntimeError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    except Exception as exc:  # database/permission failures
        print(f"error: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 1
    print(json.dumps(result, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
