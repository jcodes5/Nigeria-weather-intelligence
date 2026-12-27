"""Command line entry point for the processing worker."""

from __future__ import annotations

import argparse
import json
import sys

from nwi_core.config import get_settings
from nwi_core.db import RUN_VALIDATING, Database, ForecastRun, init_database

from .pipeline import process_run


def _latest_run_for_model(db: Database, model_id: str) -> str | None:
    with db.session() as session:
        run = (
            session.query(ForecastRun)
            .filter(ForecastRun.model_id == model_id, ForecastRun.status == RUN_VALIDATING)
            .order_by(ForecastRun.init_time.desc())
            .first()
        )
        if run is None:
            run = (
                session.query(ForecastRun)
                .filter(ForecastRun.model_id == model_id)
                .order_by(ForecastRun.init_time.desc())
                .first()
            )
        return run.id if run else None


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="nwi-process", description="NWI forecast processing worker")
    parser.add_argument("--run-id", default=None, help="Process a specific run id")
    parser.add_argument("--model", choices=["gfs", "ecmwf"], default=None, help="Process latest validated run for model")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)

    settings = get_settings()
    db = init_database(settings)
    if args.run_id:
        run_ids = [args.run_id]
    elif args.model:
        rid = _latest_run_for_model(db, args.model)
        if not rid:
            print(f"No run found for model {args.model}", file=sys.stderr)
            return 1
        run_ids = [rid]
    else:
        with db.session() as session:
            run_ids = [
                r.id
                for r in session.query(ForecastRun)
                .filter(ForecastRun.status == RUN_VALIDATING)
                .order_by(ForecastRun.init_time.desc())
                .all()
            ]
        if not run_ids:
            print("No validated runs awaiting processing", file=sys.stderr)
            return 1

    results = []
    for rid in run_ids:
        result = process_run(rid, settings=settings, db=db, log=(lambda *_a, **_k: None) if args.json else print)
        results.append(result)
    print(json.dumps(results, indent=2))
    return 0 if all(r["status"] == "published" for r in results) else 1


if __name__ == "__main__":
    raise SystemExit(main())
