"""Offline tests for scripts/provision_db_role.py validation and dry-run."""

from __future__ import annotations

import importlib.util
import pytest

from nwi_core.config import REPO_ROOT


def _load_script():  # noqa: ANN202
    path = REPO_ROOT / "scripts" / "provision_db_role.py"
    spec = importlib.util.spec_from_file_location("nwi_provision_db_role", str(path))
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_role_name_and_password_validation() -> None:
    script = _load_script()
    assert script.validate_role_name("nwi_app") == "nwi_app"
    assert script.validate_role_name("_svc_role2") == "_svc_role2"
    for bad in ("NwiApp", "nwi-app", "pg_read_all", "postgres", "public", "", "1role"):
        with pytest.raises(ValueError):
            script.validate_role_name(bad)
    with pytest.raises(ValueError):
        script.validate_password(None)
    with pytest.raises(ValueError):
        script.validate_password("short")
    assert script.validate_password("long-enough-password") == "long-enough-password"


def test_psycopg_url_normalisation() -> None:
    script = _load_script()
    assert script.psycopg_url("postgresql+psycopg://u:p@h:5432/db") == "postgresql://u:p@h:5432/db"
    assert script.psycopg_url("postgres://u:p@h/db") == "postgresql://u:p@h/db"
    assert script.psycopg_url("postgresql://u:p@h/db?sslmode=require") == (
        "postgresql://u:p@h/db?sslmode=require"
    )
    with pytest.raises(ValueError):
        script.psycopg_url("sqlite:///nwi.db")


def test_dry_run_plan_does_not_require_password(capsys) -> None:  # noqa: ANN001
    script = _load_script()
    assert script.main(["--role", "nwi_app", "--dry-run"]) == 0
    out = capsys.readouterr().out
    assert '"status": "dry_run"' in out
    assert '"role": "nwi_app"' in out
    assert "alembic_version" in out
    assert script.main(["--role", "BAD-ROLE", "--dry-run"]) == 2
