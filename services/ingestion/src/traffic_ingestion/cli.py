"""Command-line interface for registration, ingestion, and history queries."""

from __future__ import annotations

import argparse
from dataclasses import asdict
import json
import os
from pathlib import Path
import sys
from typing import Any

import psycopg

from . import repository
from .errors import IngestionError


def _read_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def _print_json(value: Any) -> None:
    print(json.dumps(value, indent=2, ensure_ascii=False, default=str))


def _connect(args: argparse.Namespace) -> psycopg.Connection:
    return repository.connect(args.database_url)


def _register_run(args: argparse.Namespace) -> int:
    payload = _read_json(Path(args.file))
    with _connect(args) as conn:
        result = repository.register_run(conn, payload, args.schema_dir)
    _print_json(
        {
            "created": result.created,
            "run": result.run,
        }
    )
    return 0


def _ingest(args: argparse.Namespace) -> int:
    with _connect(args) as conn:
        result = repository.ingest_jsonl(
            conn,
            args.file,
            expected_run_id=args.run_id,
            explicit_schema_dir=args.schema_dir,
        )
    _print_json(asdict(result))
    return 0


def _import_metadata(args: argparse.Namespace) -> int:
    payload: dict[str, Any] = {}
    if args.metadata_file:
        payload["metadata"] = _read_json(Path(args.metadata_file))
    if args.summary_file:
        payload["summary"] = _read_json(Path(args.summary_file))
    if not payload:
        raise IngestionError("provide --metadata-file and/or --summary-file")
    source = args.source or ", ".join(
        str(path)
        for path in (args.metadata_file, args.summary_file)
        if path
    )
    with _connect(args) as conn:
        repository.store_run_metadata(conn, args.run_id, source, payload)
    _print_json({"run_id": args.run_id, "stored": True, "source": source})
    return 0


def _emit_rows(rows: list[dict[str, Any]], output_format: str) -> None:
    if output_format == "json":
        _print_json(rows)
    else:
        for row in rows:
            print(json.dumps(row, ensure_ascii=False))


def _query(args: argparse.Namespace) -> int:
    filters = dict(
        lane_id=args.lane,
        intersection_id=args.intersection,
        start_s=args.start_s,
        end_s=args.end_s,
    )
    rows: list[dict[str, Any]] = []
    offset = args.offset
    with _connect(args) as conn:
        while True:
            page, has_more = repository.query_observations_page(
                conn, args.run_id, limit=args.limit, offset=offset, **filters
            )
            rows.extend(page)
            offset += len(page)
            if not has_more or not args.all:
                break
    _emit_rows(rows, args.format)
    if has_more:
        print(
            f"warning: output truncated at {len(rows)} rows; more rows exist. "
            f"Use --all, or continue with --offset {offset}.",
            file=sys.stderr,
        )
    return 0


def _follow(args: argparse.Namespace) -> int:
    from .follow import follow_run

    def report(progress):
        print(
            f"ingested {progress.inserted} rows "
            f"({progress.duplicates} duplicates) up to t={progress.latest_simulation_time_s:g} s",
            file=sys.stderr,
        )

    with _connect(args) as conn:
        progress = follow_run(
            conn,
            args.run_dir,
            poll_interval_s=args.poll_interval,
            batch_size=args.batch_size,
            start_timeout_s=args.start_timeout,
            idle_timeout_s=args.idle_timeout,
            explicit_schema_dir=args.schema_dir,
            on_batch=None if args.quiet else report,
        )
    _print_json(asdict(progress))
    return {"completed": 0, "cancelled": 130}.get(progress.status, 1)


def _recent(args: argparse.Namespace) -> int:
    with _connect(args) as conn:
        rows = repository.recent_observations(
            conn,
            args.run_id,
            args.seconds,
            lane_id=args.lane,
            intersection_id=args.intersection,
        )
    _emit_rows(rows, args.format)
    return 0


def _list_runs(args: argparse.Namespace) -> int:
    with _connect(args) as conn:
        rows = repository.list_runs(
            conn,
            status=args.status,
            scenario_id=args.scenario_id,
            limit=args.limit,
            offset=args.offset,
        )
    _print_json(rows)
    return 0


def _stats(args: argparse.Namespace) -> int:
    with _connect(args) as conn:
        result = repository.run_statistics(conn, args.run_id)
    _print_json(result)
    return 0


def _latest(args: argparse.Namespace) -> int:
    with _connect(args) as conn:
        rows = repository.latest_observations(conn, args.run_id)
    if args.format == "json":
        _print_json(rows)
    else:
        for row in rows:
            print(json.dumps(row, ensure_ascii=False))
    return 0


def _add_database_args(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--database-url",
        default=os.environ.get("DATABASE_URL"),
        help="PostgreSQL URL; defaults to DATABASE_URL",
    )


def _add_schema_arg(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--schema-dir",
        default=None,
        help="Directory containing canonical *.schema.json files",
    )


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="traffic-ingestion",
        description="Validate and persist TrafficObservation v1.0.0 data",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    register = subparsers.add_parser(
        "register-run", help="Register a canonical SimulationRun payload"
    )
    register.add_argument("--file", required=True, help="SimulationRun JSON file")
    _add_database_args(register)
    _add_schema_arg(register)
    register.set_defaults(func=_register_run)

    ingest = subparsers.add_parser(
        "ingest", help="Validate and insert a TrafficObservation JSONL file"
    )
    ingest.add_argument("--file", required=True, help="UTF-8 JSONL observations file")
    ingest.add_argument(
        "--run-id",
        default=None,
        help="Require every observation to use this run_id",
    )
    _add_database_args(ingest)
    _add_schema_arg(ingest)
    ingest.set_defaults(func=_ingest)

    metadata = subparsers.add_parser(
        "import-run-metadata",
        help="Store non-contract Module 1 metadata/summary for a run",
    )
    metadata.add_argument("--run-id", required=True)
    metadata.add_argument("--metadata-file", default=None)
    metadata.add_argument("--summary-file", default=None)
    metadata.add_argument("--source", default=None)
    _add_database_args(metadata)
    metadata.set_defaults(func=_import_metadata)

    query = subparsers.add_parser(
        "query", help="Query historical observations for a run"
    )
    query.add_argument("--run-id", required=True)
    query.add_argument("--lane", default=None)
    query.add_argument("--intersection", default=None)
    query.add_argument("--from", dest="start_s", type=float, default=None)
    query.add_argument("--to", dest="end_s", type=float, default=None)
    query.add_argument("--limit", type=int, default=1000)
    query.add_argument("--offset", type=int, default=0)
    query.add_argument(
        "--all",
        action="store_true",
        help="Fetch every matching row, paging by --limit; never truncates",
    )
    query.add_argument("--format", choices=["jsonl", "json"], default="jsonl")
    _add_database_args(query)
    query.set_defaults(func=_query)

    follow = subparsers.add_parser(
        "follow",
        help="Ingest a simulation run directory live, while the simulation writes it",
    )
    follow.add_argument("--run-dir", required=True, help="The simulation's --output directory")
    follow.add_argument("--poll-interval", type=float, default=0.5, help="Seconds between file checks")
    follow.add_argument("--batch-size", type=int, default=1000, help="Rows per committed batch")
    follow.add_argument("--start-timeout", type=float, default=60,
                        help="Seconds to wait for the run to start (metadata.json)")
    follow.add_argument("--idle-timeout", type=float, default=120,
                        help="Mark the run failed after this many seconds without new data")
    follow.add_argument("--quiet", action="store_true", help="No per-batch progress on stderr")
    _add_schema_arg(follow)
    _add_database_args(follow)
    follow.set_defaults(func=_follow)

    recent = subparsers.add_parser(
        "recent",
        help="Every observation in the last N simulation seconds of a run",
    )
    recent.add_argument("--run-id", required=True)
    recent.add_argument(
        "--seconds",
        type=float,
        default=300.0,
        help="Trailing window length in simulation seconds (default 300)",
    )
    recent.add_argument("--lane", default=None)
    recent.add_argument("--intersection", default=None)
    recent.add_argument("--format", choices=["jsonl", "json"], default="jsonl")
    _add_database_args(recent)
    recent.set_defaults(func=_recent)

    latest = subparsers.add_parser(
        "latest", help="Return the latest observation for each lane in a run"
    )
    latest.add_argument("--run-id", required=True)
    latest.add_argument("--format", choices=["jsonl", "json"], default="jsonl")
    _add_database_args(latest)
    latest.set_defaults(func=_latest)

    runs = subparsers.add_parser("list-runs", help="List registered runs")
    runs.add_argument("--status", default=None)
    runs.add_argument("--scenario-id", default=None)
    runs.add_argument("--limit", type=int, default=100)
    runs.add_argument("--offset", type=int, default=0)
    _add_database_args(runs)
    runs.set_defaults(func=_list_runs)

    stats = subparsers.add_parser("stats", help="Aggregate statistics for a run")
    stats.add_argument("--run-id", required=True)
    _add_database_args(stats)
    stats.set_defaults(func=_stats)

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return args.func(args)
    except (IngestionError, psycopg.Error, OSError, json.JSONDecodeError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
