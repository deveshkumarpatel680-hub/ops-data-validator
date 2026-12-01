"""SQLite relational audit store for batch validation runs and exception history."""

from __future__ import annotations

import sqlite3
from contextlib import closing
from pathlib import Path

from validator import ValidationResult


class AuditDatabase:
    """Manages SQLite persistence and analytics for validation runs."""

    def __init__(self, db_path: str | Path = "audit_log.db") -> None:
        self.db_path = Path(db_path)

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON;")
        return conn

    def init_db(self) -> None:
        """Create normalized audit tables and lookup indexes if missing."""
        with closing(self._connect()) as conn:
            with conn:
                conn.executescript(
                    """
                    CREATE TABLE IF NOT EXISTS batch_runs (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        source_file TEXT NOT NULL,
                        validated_at TEXT NOT NULL,
                        total_rows INTEGER NOT NULL,
                        clean_rows INTEGER NOT NULL,
                        rejected_rows INTEGER NOT NULL,
                        critical_count INTEGER NOT NULL,
                        high_count INTEGER NOT NULL,
                        medium_count INTEGER NOT NULL,
                        status TEXT NOT NULL CHECK (
                            status IN ('PASSED', 'PASSED_WITH_WARNINGS', 'FAILED_CRITICAL')
                        )
                    );

                    CREATE TABLE IF NOT EXISTS exception_logs (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        run_id INTEGER NOT NULL,
                        row_number INTEGER NOT NULL,
                        transaction_id TEXT NOT NULL,
                        rule_code TEXT NOT NULL,
                        severity TEXT NOT NULL CHECK (
                            severity IN ('CRITICAL', 'HIGH', 'MEDIUM')
                        ),
                        field_name TEXT NOT NULL,
                        message TEXT NOT NULL,
                        FOREIGN KEY (run_id) REFERENCES batch_runs(id) ON DELETE CASCADE
                    );

                    CREATE INDEX IF NOT EXISTS idx_exceptions_run_severity
                        ON exception_logs (run_id, severity);

                    CREATE INDEX IF NOT EXISTS idx_exceptions_rule
                        ON exception_logs (rule_code);
                    """
                )

    def record_run(self, result: ValidationResult) -> int:
        """Insert a batch run summary and all associated exceptions atomically."""
        self.init_db()
        with closing(self._connect()) as conn:
            with conn:
                cursor = conn.execute(
                    """
                    INSERT INTO batch_runs (
                        source_file, validated_at, total_rows, clean_rows,
                        rejected_rows, critical_count, high_count, medium_count, status
                    )
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        result.source_file,
                        result.validated_at,
                        result.total_rows,
                        len(result.clean_rows),
                        len(result.rejected_rows),
                        result.severity_counts.get("CRITICAL", 0),
                        result.severity_counts.get("HIGH", 0),
                        result.severity_counts.get("MEDIUM", 0),
                        result.run_status,
                    ),
                )
                run_id = int(cursor.lastrowid)

                if result.exceptions:
                    conn.executemany(
                        """
                        INSERT INTO exception_logs (
                            run_id, row_number, transaction_id, rule_code,
                            severity, field_name, message
                        )
                        VALUES (?, ?, ?, ?, ?, ?, ?)
                        """,
                        [
                            (
                                run_id,
                                exc.row_number,
                                exc.transaction_id,
                                exc.rule_code,
                                exc.severity,
                                exc.field_name,
                                exc.message,
                            )
                            for exc in result.exceptions
                        ],
                    )
        return run_id

    def get_run_summary(self, run_id: int) -> dict[str, object] | None:
        """Retrieve a single batch run along with its recorded exceptions."""
        self.init_db()
        with closing(self._connect()) as conn:
            run_row = conn.execute(
                "SELECT * FROM batch_runs WHERE id = ?", (run_id,)
            ).fetchone()
            if run_row is None:
                return None

            exc_rows = conn.execute(
                """
                SELECT row_number, transaction_id, rule_code, severity, field_name, message
                FROM exception_logs
                WHERE run_id = ?
                ORDER BY row_number ASC, id ASC
                """,
                (run_id,),
            ).fetchall()

            summary = dict(run_row)
            summary["exceptions"] = [dict(row) for row in exc_rows]
            return summary

    def get_recent_runs(self, limit: int = 10) -> list[dict[str, object]]:
        """List recent batch runs newest-first."""
        self.init_db()
        with closing(self._connect()) as conn:
            rows = conn.execute(
                """
                SELECT * FROM batch_runs
                ORDER BY id DESC
                LIMIT ?
                """,
                (limit,),
            ).fetchall()
            return [dict(row) for row in rows]

    def get_exception_trends(self) -> list[dict[str, object]]:
        """Aggregate exception frequency by rule and severity across all audit runs."""
        self.init_db()
        with closing(self._connect()) as conn:
            rows = conn.execute(
                """
                SELECT rule_code, severity, COUNT(*) AS occurrence_count
                FROM exception_logs
                GROUP BY rule_code, severity
                ORDER BY occurrence_count DESC, rule_code ASC
                """
            ).fetchall()
            return [dict(row) for row in rows]