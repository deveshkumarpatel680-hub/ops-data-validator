"""Generates clean/rejected CSVs, JSON summaries, and an HTML operations dashboard."""

from __future__ import annotations

import csv
import html
import json
from pathlib import Path

from validator import REQUIRED_COLUMNS, ValidationResult

REJECTED_COLUMNS: tuple[str, ...] = (
    "row_number",
    "max_severity",
    "exception_codes",
    "exception_details",
    *REQUIRED_COLUMNS,
)


def _write_csv(
    file_path: Path, fieldnames: tuple[str, ...], rows: list[dict[str, str]]
) -> None:
    with file_path.open(mode="w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fieldnames)
        writer.writeheader()
        for row in rows:
            writer.writerow({key: row.get(key, "") for key in fieldnames})


def _status_badge_class(status: str) -> str:
    if status == "PASSED":
        return "badge-pass"
    if status == "PASSED_WITH_WARNINGS":
        return "badge-warn"
    return "badge-fail"


def _severity_badge_class(severity: str) -> str:
    mapping = {
        "CRITICAL": "sev-critical",
        "HIGH": "sev-high",
        "MEDIUM": "sev-medium",
    }
    return mapping.get(severity, "sev-medium")


def _build_html_dashboard(
    result: ValidationResult,
    *,
    run_id: int | None = None,
    recent_runs: list[dict[str, object]] | None = None,
) -> str:
    summary = result.summary_dict()
    run_label = f"Run #{run_id}" if run_id is not None else "Ad-Hoc Run"
    status_class = _status_badge_class(result.run_status)

    currency_rows = "".join(
        f"<tr><td><strong>{html.escape(curr)}</strong></td>"
        f"<td class='num'>{html.escape(total)}</td></tr>"
        for curr, total in result.clean_amount_by_currency.items()
    ) or "<tr><td colspan='2' class='muted'>No clean volume recorded.</td></tr>"

    rule_rows = "".join(
        f"<tr><td><code>{html.escape(rule)}</code></td>"
        f"<td class='num'>{count}</td></tr>"
        for rule, count in result.rule_counts.items()
    ) or "<tr><td colspan='2' class='muted'>Zero rule violations detected.</td></tr>"

    exception_rows = "".join(
        f"""
        <tr>
          <td class="num">{exc.row_number}</td>
          <td><code>{html.escape(exc.transaction_id)}</code></td>
          <td><span class="pill {_severity_badge_class(exc.severity)}">{html.escape(exc.severity)}</span></td>
          <td><code>{html.escape(exc.rule_code)}</code></td>
          <td><code>{html.escape(exc.field_name)}</code></td>
          <td>{html.escape(exc.message)}</td>
        </tr>
        """
        for exc in result.exceptions
    ) or "<tr><td colspan='6' class='muted'>All records passed validation with zero exceptions.</td></tr>"

    history_section = ""
    if recent_runs:
        history_rows = "".join(
            f"""
            <tr>
              <td class="num">#{run['id']}</td>
              <td>{html.escape(str(run['validated_at']))}</td>
              <td><code>{html.escape(str(run['source_file']))}</code></td>
              <td class="num">{run['clean_rows']} / {run['total_rows']}</td>
              <td class="num">{run['critical_count']}C / {run['high_count']}H / {run['medium_count']}M</td>
              <td><span class="pill {_status_badge_class(str(run['status']))}">{html.escape(str(run['status']))}</span></td>
            </tr>
            """
            for run in recent_runs
        )
        history_section = f"""
        <section class="card">
          <h2>Recent SQLite Audit Runs</h2>
          <table>
            <thead>
              <tr>
                <th>Run</th><th>Validated At (UTC)</th><th>Source File</th>
                <th class="num">Clean / Total</th><th class="num">Exceptions</th><th>Status</th>
              </tr>
            </thead>
            <tbody>{history_rows}</tbody>
          </table>
        </section>
        """

    return f"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0" />
  <title>Operations Exception Dashboard — {html.escape(run_label)}</title>
  <style>
    :root {{
      --bg: #f1f5f9;
      --card: #ffffff;
      --text: #0f172a;
      --muted: #64748b;
      --border: #e2e8f0;
    }}
    * {{ box-sizing: border-box; }}
    body {{
      margin: 0;
      padding: 28px 20px;
      font-family: "Segoe UI", Arial, sans-serif;
      background: var(--bg);
      color: var(--text);
    }}
    .container {{ max-width: 1120px; margin: 0 auto; }}
    header {{
      display: flex;
      justify-content: space-between;
      align-items: center;
      flex-wrap: wrap;
      gap: 12px;
      margin-bottom: 20px;
    }}
    h1 {{ margin: 0; font-size: 24px; }}
    h2 {{ margin: 0 0 12px 0; font-size: 16px; color: #1e293b; }}
    .meta {{ color: var(--muted); font-size: 13px; margin-top: 4px; }}
    .kpi-grid {{
      display: grid;
      grid-template-columns: repeat(auto-fit, minmax(170px, 1fr));
      gap: 14px;
      margin-bottom: 20px;
    }}
    .kpi {{
      background: var(--card);
      border: 1px solid var(--border);
      border-radius: 10px;
      padding: 16px;
    }}
    .kpi-label {{ font-size: 12px; text-transform: uppercase; letter-spacing: 0.04em; color: var(--muted); }}
    .kpi-value {{ font-size: 26px; font-weight: 700; margin-top: 6px; }}
    .two-col {{
      display: grid;
      grid-template-columns: 1fr 1fr;
      gap: 16px;
      margin-bottom: 20px;
    }}
    .card {{
      background: var(--card);
      border: 1px solid var(--border);
      border-radius: 10px;
      padding: 18px;
      margin-bottom: 20px;
      overflow-x: auto;
    }}
    table {{ width: 100%; border-collapse: collapse; font-size: 13px; }}
    th, td {{
      padding: 9px 10px;
      border-bottom: 1px solid var(--border);
      text-align: left;
      vertical-align: top;
    }}
    th {{ background: #f8fafc; color: #334155; font-weight: 600; }}
    .num {{ text-align: right; font-variant-numeric: tabular-nums; }}
    .muted {{ color: var(--muted); text-align: center; }}
    code {{
      background: #f1f5f9;
      padding: 2px 6px;
      border-radius: 4px;
      font-size: 12px;
    }}
    .pill {{
      display: inline-block;
      padding: 3px 10px;
      border-radius: 999px;
      font-size: 11px;
      font-weight: 700;
      letter-spacing: 0.03em;
    }}
    .badge-pass {{ background: #dcfce7; color: #166534; }}
    .badge-warn {{ background: #fef3c7; color: #92400e; }}
    .badge-fail {{ background: #fee2e2; color: #991b1b; }}
    .sev-critical {{ background: #dc2626; color: #ffffff; }}
    .sev-high {{ background: #ea580c; color: #ffffff; }}
    .sev-medium {{ background: #ca8a04; color: #ffffff; }}
    @media (max-width: 760px) {{
      .two-col {{ grid-template-columns: 1fr; }}
    }}
  </style>
</head>
<body>
  <div class="container">
    <header>
      <div>
        <h1>Automated Data Validation &amp; Exception Dashboard</h1>
        <div class="meta">
          {html.escape(run_label)} &bull; Source: <code>{html.escape(result.source_file)}</code>
          &bull; Validated: {html.escape(result.validated_at)}
        </div>
      </div>
      <span class="pill {status_class}">{html.escape(result.run_status)}</span>
    </header>

    <section class="kpi-grid">
      <div class="kpi">
        <div class="kpi-label">Total Records</div>
        <div class="kpi-value">{result.total_rows}</div>
      </div>
      <div class="kpi">
        <div class="kpi-label">Clean Records</div>
        <div class="kpi-value" style="color:#15803d;">{len(result.clean_rows)}</div>
      </div>
      <div class="kpi">
        <div class="kpi-label">Quarantined Rows</div>
        <div class="kpi-value" style="color:#b91c1c;">{len(result.rejected_rows)}</div>
      </div>
      <div class="kpi">
        <div class="kpi-label">Batch Pass Rate</div>
        <div class="kpi-value">{summary['pass_rate_pct']}%</div>
      </div>
      <div class="kpi">
        <div class="kpi-label">Severity Triage</div>
        <div class="kpi-value" style="font-size:16px;margin-top:12px;">
          <span class="pill sev-critical">{result.severity_counts['CRITICAL']} CRIT</span>
          <span class="pill sev-high">{result.severity_counts['HIGH']} HIGH</span>
          <span class="pill sev-medium">{result.severity_counts['MEDIUM']} MED</span>
        </div>
      </div>
    </section>

    <div class="two-col">
      <section class="card" style="margin-bottom:0;">
        <h2>Clean Settlement Volume by Currency</h2>
        <table>
          <thead><tr><th>Currency</th><th class="num">Total Amount</th></tr></thead>
          <tbody>{currency_rows}</tbody>
        </table>
      </section>
      <section class="card" style="margin-bottom:0;">
        <h2>Violations by Rule Code</h2>
        <table>
          <thead><tr><th>Rule Code</th><th class="num">Count</th></tr></thead>
          <tbody>{rule_rows}</tbody>
        </table>
      </section>
    </div>

    <section class="card">
      <h2>Quarantined Exceptions Queue ({len(result.exceptions)})</h2>
      <table>
        <thead>
          <tr>
            <th class="num">Row</th>
            <th>Transaction ID</th>
            <th>Severity</th>
            <th>Rule Code</th>
            <th>Field</th>
            <th>Diagnostic Message</th>
          </tr>
        </thead>
        <tbody>{exception_rows}</tbody>
      </table>
    </section>

    {history_section}
  </div>
</body>
</html>
"""


def generate_reports(
    result: ValidationResult,
    output_dir: str | Path,
    *,
    run_id: int | None = None,
    recent_runs: list[dict[str, object]] | None = None,
) -> dict[str, Path]:
    """Write clean CSV, rejected CSV, JSON audit summary, and HTML dashboard."""
    out_path = Path(output_dir)
    out_path.mkdir(parents=True, exist_ok=True)

    clean_csv = out_path / "clean_transactions.csv"
    rejected_csv = out_path / "rejected_transactions.csv"
    summary_json = out_path / "audit_summary.json"
    dashboard_html = out_path / "exception_dashboard.html"

    _write_csv(clean_csv, REQUIRED_COLUMNS, result.clean_rows)
    _write_csv(rejected_csv, REJECTED_COLUMNS, result.rejected_rows)

    payload = result.summary_dict()
    if run_id is not None:
        payload["run_id"] = run_id

    summary_json.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    dashboard_html.write_text(
        _build_html_dashboard(result, run_id=run_id, recent_runs=recent_runs),
        encoding="utf-8",
    )

    return {
        "clean_csv": clean_csv,
        "rejected_csv": rejected_csv,
        "summary_json": summary_json,
        "dashboard_html": dashboard_html,
    }