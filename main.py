"""CLI entrypoint for the Automated Data Validation & Operations Exception Tool."""

from __future__ import annotations

import argparse
import sys
from decimal import Decimal, InvalidOperation
from pathlib import Path

from audit_db import AuditDatabase
from report_generator import generate_reports
from validator import DEFAULT_HIGH_VALUE_THRESHOLD, validate_csv_file


def _parse_threshold(raw: str) -> Decimal:
    try:
        value = Decimal(raw)
        if not value.is_finite() or value <= Decimal("0"):
            raise ValueError
        return value
    except (InvalidOperation, ValueError) as exc:
        raise argparse.ArgumentTypeError(
            f"Threshold must be a positive decimal number (got '{raw}')."
        ) from exc


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=(
            "Validate financial transaction CSV batches, quarantine anomalies, "
            "persist audit trails to SQLite, and generate an HTML exception dashboard."
        )
    )
    parser.add_argument(
        "--input",
        default="sample_data/transactions_batch.csv",
        help="Path to the input transaction CSV file (default: sample_data/transactions_batch.csv).",
    )
    parser.add_argument(
        "--output-dir",
        default="output",
        help="Directory where clean/rejected CSV, JSON, and HTML reports are written.",
    )
    parser.add_argument(
        "--db",
        default="audit_log.db",
        help="Path to the SQLite audit database (default: audit_log.db).",
    )
    parser.add_argument(
        "--high-value-threshold",
        type=_parse_threshold,
        default=DEFAULT_HIGH_VALUE_THRESHOLD,
        help="Threshold above which transactions are flagged for manual review (default: 10000.00).",
    )
    parser.add_argument(
        "--no-fail-on-critical",
        action="store_true",
        help="Return exit code 0 even when CRITICAL anomalies are detected.",
    )
    return parser


def run_cli(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    try:
        result = validate_csv_file(
            Path(args.input),
            high_value_threshold=args.high_value_threshold,
        )
    except (FileNotFoundError, ValueError) as exc:
        print(f"[ERROR] Validation aborted: {exc}", file=sys.stderr)
        return 1

    db = AuditDatabase(args.db)
    run_id = db.record_run(result)
    recent_runs = db.get_recent_runs(limit=5)
    artifacts = generate_reports(
        result,
        args.output_dir,
        run_id=run_id,
        recent_runs=recent_runs,
    )

    print("=" * 68)
    print(f"OPS DATA VALIDATION REPORT  |  Audit Run #{run_id}  |  Status: {result.run_status}")
    print("=" * 68)
    print(f"Source File   : {result.source_file}")
    print(f"Total Rows    : {result.total_rows}")
    print(f"Clean Rows    : {len(result.clean_rows)}")
    print(f"Quarantined   : {len(result.rejected_rows)}")
    print(
        "Severities    : "
        f"CRITICAL={result.severity_counts['CRITICAL']}  "
        f"HIGH={result.severity_counts['HIGH']}  "
        f"MEDIUM={result.severity_counts['MEDIUM']}"
    )
    print("-" * 68)
    print("Generated Artifacts:")
    for label, path in artifacts.items():
        print(f"  - {label:14s}: {path}")
    print("=" * 68)

    if result.has_critical_failures and not args.no_fail_on_critical:
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(run_cli())