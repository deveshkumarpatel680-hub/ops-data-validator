"""Automated unit and integration tests for ops-data-validator."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path

import pytest

from audit_db import AuditDatabase
from main import run_cli
from report_generator import generate_reports
from validator import validate_csv_file, validate_rows

FIXED_NOW = datetime(2026, 11, 29, 12, 0, 0, tzinfo=timezone.utc)


def _valid_row(**overrides: str) -> dict[str, str]:
    base = {
        "transaction_id": "TXN-9001",
        "account_id": "ACC-901",
        "merchant_name": "Standard Merchant",
        "amount": "100.00",
        "currency": "USD",
        "status": "SETTLED",
        "timestamp": "2026-11-28T10:00:00Z",
    }
    base.update(overrides)
    return base


def test_sample_batch_counts_severities_and_currency_totals() -> None:
    sample_path = Path("sample_data/transactions_batch.csv")
    result = validate_csv_file(sample_path, reference_time=FIXED_NOW)

    assert result.total_rows == 20
    assert len(result.clean_rows) == 10
    assert len(result.rejected_rows) == 10
    assert result.run_status == "FAILED_CRITICAL"
    assert result.severity_counts == {"CRITICAL": 4, "HIGH": 4, "MEDIUM": 2}
    assert result.clean_amount_by_currency == {
        "CAD": "615.80",
        "EUR": "840.50",
        "GBP": "2402.25",
        "INR": "4378.75",
        "USD": "2749.98",
    }


def test_clean_batch_uses_exact_decimal_arithmetic() -> None:
    rows = [
        _valid_row(transaction_id="TXN-1", amount="0.10"),
        _valid_row(transaction_id="TXN-2", amount="0.20"),
    ]
    result = validate_rows(rows, reference_time=FIXED_NOW)

    assert result.run_status == "PASSED"
    assert len(result.clean_rows) == 2
    assert result.exceptions == []
    assert result.clean_amount_by_currency == {"USD": "0.30"}


def test_missing_schema_columns_raises_value_error(tmp_path: Path) -> None:
    bad_csv = tmp_path / "missing_cols.csv"
    bad_csv.write_text("transaction_id,amount\nTXN-1,50.00\n", encoding="utf-8")

    with pytest.raises(ValueError, match="missing required columns"):
        validate_csv_file(bad_csv, reference_time=FIXED_NOW)


def test_missing_field_and_duplicate_transaction_are_critical() -> None:
    rows = [
        _valid_row(transaction_id="TXN-DUP"),
        _valid_row(transaction_id="TXN-DUP"),
        _valid_row(transaction_id="TXN-EMPTY", account_id=""),
    ]
    result = validate_rows(rows, reference_time=FIXED_NOW)

    rule_codes = [exc.rule_code for exc in result.exceptions]
    assert "DUPLICATE_TRANSACTION" in rule_codes
    assert "MISSING_REQUIRED_FIELD" in rule_codes
    assert result.severity_counts["CRITICAL"] == 2
    assert len(result.clean_rows) == 1


def test_amount_rules_cover_non_numeric_negative_precision_and_high_value() -> None:
    rows = [
        _valid_row(transaction_id="TXN-A", amount="not-a-number"),
        _valid_row(transaction_id="TXN-B", amount="-15.00"),
        _valid_row(transaction_id="TXN-C", amount="12.345"),
        _valid_row(transaction_id="TXN-D", amount="6000.00"),
    ]
    result = validate_rows(
        rows,
        high_value_threshold=Decimal("5000.00"),
        reference_time=FIXED_NOW,
    )

    assert result.rule_counts == {
        "EXCESS_DECIMAL_PRECISION": 1,
        "HIGH_VALUE_REVIEW": 1,
        "INVALID_AMOUNT": 2,
    }
    assert result.severity_counts == {"CRITICAL": 2, "HIGH": 0, "MEDIUM": 2}


def test_currency_status_and_timestamp_rules() -> None:
    rows = [
        _valid_row(transaction_id="TXN-1", currency="DOGE"),
        _valid_row(transaction_id="TXN-2", status="VOIDED"),
        _valid_row(transaction_id="TXN-3", timestamp="29/11/2026 10:00"),
        _valid_row(transaction_id="TXN-4", timestamp="2027-01-01T00:00:00Z"),
    ]
    result = validate_rows(rows, reference_time=FIXED_NOW)

    assert result.rule_counts == {
        "FUTURE_TIMESTAMP": 1,
        "INVALID_STATUS": 1,
        "INVALID_TIMESTAMP": 1,
        "UNSUPPORTED_CURRENCY": 1,
    }
    assert result.severity_counts["HIGH"] == 4
    assert result.run_status == "PASSED_WITH_WARNINGS"


def test_audit_database_records_runs_and_aggregates_trends(tmp_path: Path) -> None:
    db = AuditDatabase(tmp_path / "test_audit.db")
    sample_result = validate_csv_file(
        Path("sample_data/transactions_batch.csv"), reference_time=FIXED_NOW
    )

    run_id = db.record_run(sample_result)
    assert run_id == 1

    saved = db.get_run_summary(run_id)
    assert saved is not None
    assert saved["total_rows"] == 20
    assert saved["critical_count"] == 4
    assert len(saved["exceptions"]) == 10

    trends = db.get_exception_trends()
    assert trends[0]["rule_code"] == "INVALID_AMOUNT"
    assert trends[0]["occurrence_count"] == 2
    assert len(db.get_recent_runs(limit=5)) == 1


def test_report_generator_creates_all_artifacts_and_escapes_html(tmp_path: Path) -> None:
    rows = [
        _valid_row(transaction_id="TXN-OK"),
        _valid_row(
            transaction_id="<script>alert(1)</script>",
            currency="BAD",
        ),
    ]
    result = validate_rows(rows, reference_time=FIXED_NOW)
    artifacts = generate_reports(result, tmp_path / "out", run_id=42)

    for path in artifacts.values():
        assert path.exists()

    summary_data = json.loads(artifacts["summary_json"].read_text(encoding="utf-8"))
    assert summary_data["run_id"] == 42
    assert summary_data["clean_rows"] == 1
    assert summary_data["rejected_rows"] == 1

    html_text = artifacts["dashboard_html"].read_text(encoding="utf-8")
    assert "<script>alert(1)</script>" not in html_text
    assert "&lt;script&gt;alert(1)&lt;/script&gt;" in html_text


def test_cli_returns_expected_exit_codes(tmp_path: Path) -> None:
    db_file = tmp_path / "cli_audit.db"

    # 1. Sample batch has critical failures -> exit code 2
    code_critical = run_cli(
        [
            "--input",
            "sample_data/transactions_batch.csv",
            "--output-dir",
            str(tmp_path / "out_fail"),
            "--db",
            str(db_file),
        ]
    )
    assert code_critical == 2

    # 2. Clean CSV batch -> exit code 0
    clean_csv = tmp_path / "clean.csv"
    clean_csv.write_text(
        "transaction_id,account_id,merchant_name,amount,currency,status,timestamp\n"
        "TXN-1,ACC-1,Alpha Corp,250.00,USD,SETTLED,2026-11-28T09:00:00Z\n",
        encoding="utf-8",
    )
    code_clean = run_cli(
        [
            "--input",
            str(clean_csv),
            "--output-dir",
            str(tmp_path / "out_pass"),
            "--db",
            str(db_file),
        ]
    )
    assert code_clean == 0

    # 3. Missing input file -> exit code 1
    code_missing = run_cli(["--input", str(tmp_path / "does_not_exist.csv")])
    assert code_missing == 1