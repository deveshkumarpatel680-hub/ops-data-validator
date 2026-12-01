"""Automated financial transaction validation and exception triage engine."""

from __future__ import annotations

import csv
from collections import Counter
from dataclasses import dataclass, field
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Iterable

REQUIRED_COLUMNS: tuple[str, ...] = (
    "transaction_id",
    "account_id",
    "merchant_name",
    "amount",
    "currency",
    "status",
    "timestamp",
)

SUPPORTED_CURRENCIES: frozenset[str] = frozenset(
    {"USD", "EUR", "GBP", "INR", "CAD", "AUD", "JPY", "SGD"}
)

ALLOWED_STATUSES: frozenset[str] = frozenset({"SETTLED", "PENDING", "REVERSED"})

DEFAULT_HIGH_VALUE_THRESHOLD = Decimal("10000.00")

SEVERITY_RANK: dict[str, int] = {
    "CRITICAL": 3,
    "HIGH": 2,
    "MEDIUM": 1,
}


@dataclass(frozen=True)
class ValidationException:
    """Single rule violation detected on an input transaction row."""

    row_number: int
    transaction_id: str
    rule_code: str
    severity: str
    field_name: str
    message: str

    def to_dict(self) -> dict[str, object]:
        return {
            "row_number": self.row_number,
            "transaction_id": self.transaction_id,
            "rule_code": self.rule_code,
            "severity": self.severity,
            "field_name": self.field_name,
            "message": self.message,
        }


@dataclass
class ValidationResult:
    """Aggregated outcome of validating a transaction batch."""

    source_file: str
    validated_at: str
    total_rows: int
    clean_rows: list[dict[str, str]] = field(default_factory=list)
    rejected_rows: list[dict[str, str]] = field(default_factory=list)
    exceptions: list[ValidationException] = field(default_factory=list)
    severity_counts: dict[str, int] = field(
        default_factory=lambda: {"CRITICAL": 0, "HIGH": 0, "MEDIUM": 0}
    )
    rule_counts: dict[str, int] = field(default_factory=dict)
    clean_amount_by_currency: dict[str, str] = field(default_factory=dict)

    @property
    def has_critical_failures(self) -> bool:
        return self.severity_counts.get("CRITICAL", 0) > 0

    @property
    def run_status(self) -> str:
        if self.has_critical_failures:
            return "FAILED_CRITICAL"
        if self.exceptions:
            return "PASSED_WITH_WARNINGS"
        return "PASSED"

    def summary_dict(self) -> dict[str, object]:
        pass_rate = (
            round((len(self.clean_rows) / self.total_rows) * 100, 2)
            if self.total_rows > 0
            else 100.0
        )
        return {
            "source_file": self.source_file,
            "validated_at": self.validated_at,
            "run_status": self.run_status,
            "total_rows": self.total_rows,
            "clean_rows": len(self.clean_rows),
            "rejected_rows": len(self.rejected_rows),
            "pass_rate_pct": pass_rate,
            "severity_counts": dict(self.severity_counts),
            "rule_counts": dict(self.rule_counts),
            "clean_amount_by_currency": dict(self.clean_amount_by_currency),
            "exceptions": [exc.to_dict() for exc in self.exceptions],
        }


def _parse_iso_timestamp(raw_value: str) -> datetime:
    """Parse strict ISO-8601 timestamp string and normalize to UTC."""
    if "T" not in raw_value:
        raise ValueError("Missing ISO-8601 'T' separator")
    normalized = raw_value.replace("Z", "+00:00")
    parsed = datetime.fromisoformat(normalized)
    if parsed.tzinfo is None:
        return parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def validate_rows(
    rows: Iterable[dict[str, str]],
    source_file: str = "in-memory",
    *,
    high_value_threshold: Decimal = DEFAULT_HIGH_VALUE_THRESHOLD,
    reference_time: datetime | None = None,
) -> ValidationResult:
    """Validate normalized transaction dictionaries and separate clean vs quarantined rows."""
    now_utc = (
        reference_time.astimezone(timezone.utc)
        if reference_time is not None
        else datetime.now(timezone.utc)
    )

    clean_rows: list[dict[str, str]] = []
    rejected_rows: list[dict[str, str]] = []
    all_exceptions: list[ValidationException] = []
    severity_counts = {"CRITICAL": 0, "HIGH": 0, "MEDIUM": 0}
    rule_counter: Counter[str] = Counter()
    currency_totals: dict[str, Decimal] = {}
    seen_transaction_ids: set[str] = set()
    total_rows = 0

    for row_number, raw_row in enumerate(rows, start=2):
        total_rows += 1
        row = {col: (raw_row.get(col) or "").strip() for col in REQUIRED_COLUMNS}
        txn_id = row["transaction_id"] or f"ROW-{row_number}"
        row_exceptions: list[ValidationException] = []

        # 1. Required fields check
        for col in REQUIRED_COLUMNS:
            if not row[col]:
                row_exceptions.append(
                    ValidationException(
                        row_number=row_number,
                        transaction_id=txn_id,
                        rule_code="MISSING_REQUIRED_FIELD",
                        severity="CRITICAL",
                        field_name=col,
                        message=f"Required field '{col}' is empty.",
                    )
                )

        # 2. Duplicate transaction ID check
        if row["transaction_id"]:
            if row["transaction_id"] in seen_transaction_ids:
                row_exceptions.append(
                    ValidationException(
                        row_number=row_number,
                        transaction_id=txn_id,
                        rule_code="DUPLICATE_TRANSACTION",
                        severity="CRITICAL",
                        field_name="transaction_id",
                        message=f"Duplicate transaction_id '{row['transaction_id']}' detected in batch.",
                    )
                )
            else:
                seen_transaction_ids.add(row["transaction_id"])

        # 3. Amount parsing, positivity, precision, and high-value check
        parsed_amount: Decimal | None = None
        if row["amount"]:
            try:
                candidate = Decimal(row["amount"])
                if not candidate.is_finite():
                    raise InvalidOperation("Non-finite decimal")
                parsed_amount = candidate
            except InvalidOperation:
                row_exceptions.append(
                    ValidationException(
                        row_number=row_number,
                        transaction_id=txn_id,
                        rule_code="INVALID_AMOUNT",
                        severity="CRITICAL",
                        field_name="amount",
                        message=f"Amount '{row['amount']}' is not a valid decimal number.",
                    )
                )

        if parsed_amount is not None:
            if parsed_amount <= Decimal("0"):
                row_exceptions.append(
                    ValidationException(
                        row_number=row_number,
                        transaction_id=txn_id,
                        rule_code="INVALID_AMOUNT",
                        severity="CRITICAL",
                        field_name="amount",
                        message=f"Amount '{parsed_amount}' must be strictly greater than zero.",
                    )
                )
            else:
                exponent = parsed_amount.as_tuple().exponent
                if isinstance(exponent, int) and exponent < -2:
                    row_exceptions.append(
                        ValidationException(
                            row_number=row_number,
                            transaction_id=txn_id,
                            rule_code="EXCESS_DECIMAL_PRECISION",
                            severity="MEDIUM",
                            field_name="amount",
                            message=(
                                f"Amount '{row['amount']}' exceeds 2 decimal places "
                                "and requires rounding review."
                            ),
                        )
                    )
                if parsed_amount > high_value_threshold:
                    row_exceptions.append(
                        ValidationException(
                            row_number=row_number,
                            transaction_id=txn_id,
                            rule_code="HIGH_VALUE_REVIEW",
                            severity="MEDIUM",
                            field_name="amount",
                            message=(
                                f"Amount '{parsed_amount}' exceeds manual review threshold "
                                f"of {high_value_threshold}."
                            ),
                        )
                    )

        # 4. ISO currency check
        normalized_currency = row["currency"].upper()
        if row["currency"] and normalized_currency not in SUPPORTED_CURRENCIES:
            row_exceptions.append(
                ValidationException(
                    row_number=row_number,
                    transaction_id=txn_id,
                    rule_code="UNSUPPORTED_CURRENCY",
                    severity="HIGH",
                    field_name="currency",
                    message=f"Currency '{row['currency']}' is not in the supported ISO allowlist.",
                )
            )

        # 5. Settlement status check
        normalized_status = row["status"].upper()
        if row["status"] and normalized_status not in ALLOWED_STATUSES:
            row_exceptions.append(
                ValidationException(
                    row_number=row_number,
                    transaction_id=txn_id,
                    rule_code="INVALID_STATUS",
                    severity="HIGH",
                    field_name="status",
                    message=(
                        f"Status '{row['status']}' is invalid; expected one of "
                        f"{sorted(ALLOWED_STATUSES)}."
                    ),
                )
            )

        # 6. Timestamp format and future-date check
        if row["timestamp"]:
            try:
                parsed_ts = _parse_iso_timestamp(row["timestamp"])
                if parsed_ts > now_utc:
                    row_exceptions.append(
                        ValidationException(
                            row_number=row_number,
                            transaction_id=txn_id,
                            rule_code="FUTURE_TIMESTAMP",
                            severity="HIGH",
                            field_name="timestamp",
                            message=f"Timestamp '{row['timestamp']}' is in the future.",
                        )
                    )
            except ValueError:
                row_exceptions.append(
                    ValidationException(
                        row_number=row_number,
                        transaction_id=txn_id,
                        rule_code="INVALID_TIMESTAMP",
                        severity="HIGH",
                        field_name="timestamp",
                        message=(
                            f"Timestamp '{row['timestamp']}' does not match "
                            "ISO-8601 format (YYYY-MM-DDTHH:MM:SSZ)."
                        ),
                    )
                )

        # Route clean vs quarantined rows
        if row_exceptions:
            all_exceptions.extend(row_exceptions)
            for exc in row_exceptions:
                severity_counts[exc.severity] += 1
                rule_counter[exc.rule_code] += 1

            max_severity = max(
                (exc.severity for exc in row_exceptions),
                key=lambda sev: SEVERITY_RANK[sev],
            )
            quarantined = dict(row)
            quarantined["row_number"] = str(row_number)
            quarantined["max_severity"] = max_severity
            quarantined["exception_codes"] = ";".join(
                exc.rule_code for exc in row_exceptions
            )
            quarantined["exception_details"] = " | ".join(
                exc.message for exc in row_exceptions
            )
            rejected_rows.append(quarantined)
        else:
            row["currency"] = normalized_currency
            row["status"] = normalized_status
            clean_rows.append(row)
            if parsed_amount is not None:
                currency_totals[normalized_currency] = (
                    currency_totals.get(normalized_currency, Decimal("0.00"))
                    + parsed_amount
                )

    formatted_totals = {
        currency: f"{total.quantize(Decimal('0.01'))}"
        for currency, total in sorted(currency_totals.items())
    }

    return ValidationResult(
        source_file=source_file,
        validated_at=now_utc.isoformat().replace("+00:00", "Z"),
        total_rows=total_rows,
        clean_rows=clean_rows,
        rejected_rows=rejected_rows,
        exceptions=all_exceptions,
        severity_counts=severity_counts,
        rule_counts=dict(sorted(rule_counter.items())),
        clean_amount_by_currency=formatted_totals,
    )


def validate_csv_file(
    csv_path: str | Path,
    *,
    high_value_threshold: Decimal = DEFAULT_HIGH_VALUE_THRESHOLD,
    reference_time: datetime | None = None,
) -> ValidationResult:
    """Read a transaction CSV file, verify its header schema, and validate all rows."""
    path = Path(csv_path)
    if not path.exists():
        raise FileNotFoundError(f"Input CSV not found: {path}")

    with path.open(mode="r", encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle)
        if not reader.fieldnames:
            raise ValueError("Input CSV file is empty or missing a header row.")

        cleaned_headers = {h.strip() for h in reader.fieldnames if h}
        missing_columns = [
            col for col in REQUIRED_COLUMNS if col not in cleaned_headers
        ]
        if missing_columns:
            raise ValueError(
                f"CSV schema error: missing required columns {missing_columns}."
            )

        return validate_rows(
            reader,
            source_file=str(path),
            high_value_threshold=high_value_threshold,
            reference_time=reference_time,
        )