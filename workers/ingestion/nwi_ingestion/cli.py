"""Command line entry point for the ingestion worker."""

from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime

from nwi_core.config import get_settings
from nwi_core.db import init_database

from .pipeline import SUPPORTED_MODELS, discover_cycle, ingest_model


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="nwi-ingest", description="NWI forecast ingestion worker")
    sub = parser.add_subparsers(dest="command", required=True)

    run_p = sub.add_parser("run", help="Discover, download and validate the latest cycle")
    run_p.add_argument("--model", choices=[*SUPPORTED_MODELS, "all"], default="all")
    run_p.add_argument("--lead-hours", type=int, default=None)
    run_p.add_argument("--init-time", default=None, help="Explicit cycle init time (ISO 8601 UTC)")
    run_p.add_argument("--force", action="store_true", help="Re-ingest a published run")
    run_p.add_argument("--json", action="store_true", help="Print machine-readable summary only")

    disc_p = sub.add_parser("discover", help="Show the latest complete cycle without downloading")
    disc_p.add_argument("--model", choices=SUPPORTED_MODELS, required=True)
    disc_p.add_argument("--lead-hours", type=int, default=None)

    args = parser.parse_args(argv)

    if args.command == "discover":
        result = discover_cycle(args.model, lead_hours=args.lead_hours)
        print(json.dumps(result, indent=2))
        return 0

    models = list(SUPPORTED_MODELS) if args.model == "all" else [args.model]
    db = init_database(get_settings())
    summaries = []
    init_time = None
    if args.init_time:
        text = args.init_time.replace("Z", "+00:00")
        init_time = datetime.fromisoformat(text)

    for model in models:
        summary = ingest_model(
            model,
            db=db,
            init_time=init_time,
            lead_hours=args.lead_hours,
            force=args.force,
            log=(lambda *_a, **_k: None) if args.json else print,
        )
        summaries.append(summary)
        if not args.json and summary["status"] == "failed":
            print(f"ERROR {model}: {summary['error']}", file=sys.stderr)

    print(json.dumps(summaries, indent=2))
    return 0 if all(s["status"] in ("validated", "skipped") for s in summaries) else 1


if __name__ == "__main__":
    raise SystemExit(main())
