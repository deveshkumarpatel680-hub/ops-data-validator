# Automated Data Validation & Operations Exception Tool

A Python CLI validation engine and relational audit pipeline that ingests financial transaction CSV batches, enforces deterministic data-integrity rules using exact `Decimal` arithmetic, quarantines anomalies by severity, persists audit trails in SQLite, and generates an HTML Operations Exception Dashboard.

![Operations Exception Dashboard Overview](screenshots/01-exception-dashboard.png)

![Quarantined Exceptions Queue and Audit History](screenshots/02-exceptions-queue.png)

## Key Capabilities

* **Exact Financial Arithmetic:** Uses Python's `decimal.Decimal` (never floating-point math) to validate amounts, enforce 2-decimal precision, and aggregate clean settlement totals by currency.
* **Three-Tier Severity Triage:** Routes every row to either `clean_transactions.csv` or `rejected_transactions.csv` with diagnostic metadata across `CRITICAL`, `HIGH`, and `MEDIUM` severity levels.
* **Normalized SQLite Audit Trail:** Atomically persists batch metrics (`batch_runs`) and row-level violations (`exception_logs`) with foreign-key cascades and SQL trend aggregations.
* **Multi-Format Reporting:** Produces clean/quarantined CSVs, a structured JSON audit payload, and an XSS-escaped HTML dashboard displaying KPIs, rule distributions, and recent run history.
* **CI/CD Pipeline Exit Codes:** Returns exit code `0` for clean/warning batches, `2` when `CRITICAL` failures are detected, and `1` on missing files or schema errors.

## Validation Rules

| Rule Code | Severity | Condition Checked |
| :--- | :--- | :--- |
| `MISSING_REQUIRED_FIELD` | `CRITICAL` | Any of the 7 required schema fields is blank |
| `DUPLICATE_TRANSACTION` | `CRITICAL` | Repeated `transaction_id` within the same batch |
| `INVALID_AMOUNT` | `CRITICAL` | Non-numeric, non-finite, zero, or negative transaction amount |
| `UNSUPPORTED_CURRENCY` | `HIGH` | Currency code outside the ISO allowlist (`USD`, `EUR`, `GBP`, `INR`, `CAD`, `AUD`, `JPY`, `SGD`) |
| `INVALID_STATUS` | `HIGH` | Status outside allowed states (`SETTLED`, `PENDING`, `REVERSED`) |
| `INVALID_TIMESTAMP` | `HIGH` | Timestamp does not conform to ISO-8601 (`YYYY-MM-DDTHH:MM:SSZ`) |
| `FUTURE_TIMESTAMP` | `HIGH` | Timestamp is later than current UTC validation time |
| `EXCESS_DECIMAL_PRECISION` | `MEDIUM` | Amount contains more than 2 decimal places |
| `HIGH_VALUE_REVIEW` | `MEDIUM` | Amount exceeds configurable manual-review threshold (default `10000.00`) |

## Project Structure

```text
ops-data-validator/
├── main.py                              # CLI entrypoint and pipeline exit-code orchestration
├── validator.py                         # Schema & row validation engine (Decimal + severity triage)
├── audit_db.py                          # SQLite relational audit store (batch_runs, exception_logs)
├── report_generator.py                  # Clean/rejected CSV, JSON, and HTML dashboard builder
├── sample_data/
│   └── transactions_batch.csv           # 20-row sample batch (10 clean, 10 mixed anomalies)
├── tests/
│   └── test_validator.py                # 9 automated pytest unit & integration tests
├── screenshots/
│   └── 01-exception-dashboard.png       # Generated HTML exception dashboard preview
├── requirements.txt
└── README.md
```

## Quick Start

### 1. Create a Virtual Environment & Install Dependencies

```bash
python -m venv venv
# Windows
venv\Scripts\activate
# macOS / Linux
source venv/bin/activate

pip install -r requirements.txt
```

### 2. Run the Validation Pipeline

```bash
python main.py --input sample_data/transactions_batch.csv --output-dir output
```

Optional CLI flags:
* `--db audit_log.db` — Custom SQLite database path
* `--high-value-threshold 10000.00` — Custom manual-review threshold
* `--no-fail-on-critical` — Exit with code `0` even when `CRITICAL` rows are quarantined

### 3. Run the Automated Test Suite

```bash
python -m pytest -v
```

## Tech Stack

* **Core Engine:** Python 3 (Standard Library: `csv`, `decimal`, `sqlite3`, `json`, `html`, `argparse`)
* **Testing:** `pytest`
* **Storage:** SQLite (indexed relational audit tables)