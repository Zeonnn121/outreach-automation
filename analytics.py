from datetime import datetime
import html
from pathlib import Path
from typing import Any, Dict, List
import webbrowser

import db

DEFAULT_REPORT_PATH = Path("analytics_report.html")


def _is_truthy(value: Any) -> bool:
    return str(value or "").strip().lower() in ("1", "true", "yes")


def _safe_int(value: Any) -> int:
    try:
        return int(str(value or "0").strip())
    except ValueError:
        return 0


def compute_stats() -> Dict[str, Any]:
    """Compute outreach, reply, follow-up, and pipeline metrics from CSV files."""
    db.init_db()
    history_rows = db.read_rows(db.HISTORY_FILE)
    recruiter_rows = db.read_rows(db.RECRUITERS_FILE)

    total_scraped = len(recruiter_rows)
    pending_leads = sum(
        1
        for r in recruiter_rows
        if str(r.get("email_sent_status", "")).strip().lower() in ("", "pending")
    )

    sent = 0
    failed = 0
    replied = 0
    followups_sent = 0

    by_candidate: Dict[str, Dict[str, Any]] = {}
    by_role: Dict[str, Dict[str, Any]] = {}

    for row in history_rows:
        status = str(row.get("email_sent_status", "")).strip().lower()
        is_replied = _is_truthy(row.get("replied"))
        f_count = _safe_int(row.get("followup_count"))

        candidate = str(row.get("candidate", "")).strip() or "Unknown"
        role = str(row.get("role", "")).strip() or "Unspecified"

        c_bucket = by_candidate.setdefault(
            candidate, {"sent": 0, "failed": 0, "replied": 0, "followups": 0}
        )
        r_bucket = by_role.setdefault(
            role, {"sent": 0, "failed": 0, "replied": 0, "followups": 0}
        )

        if status == "sent":
            sent += 1
            c_bucket["sent"] += 1
            r_bucket["sent"] += 1
        elif status == "failed":
            failed += 1
            c_bucket["failed"] += 1
            r_bucket["failed"] += 1

        if is_replied:
            replied += 1
            c_bucket["replied"] += 1
            r_bucket["replied"] += 1

        if f_count > 0:
            followups_sent += f_count
            c_bucket["followups"] += f_count
            r_bucket["followups"] += f_count

    for bucket_map in (by_candidate, by_role):
        for b in bucket_map.values():
            b["reply_rate"] = round((b["replied"] / b["sent"]) * 100, 1) if b["sent"] else 0.0

    total_attempts = sent + failed
    delivery_rate = round((sent / total_attempts) * 100, 1) if total_attempts else 0.0
    reply_rate = round((replied / sent) * 100, 1) if sent else 0.0
    followup_rate = round((followups_sent / sent) * 100, 1) if sent else 0.0

    return {
        "generated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "total_scraped": total_scraped,
        "pending_leads": pending_leads,
        "total_attempts": total_attempts,
        "sent": sent,
        "failed": failed,
        "replied": replied,
        "followups_sent": followups_sent,
        "delivery_rate": delivery_rate,
        "reply_rate": reply_rate,
        "followup_rate": followup_rate,
        "by_candidate": by_candidate,
        "by_role": by_role,
        "recent_rows": list(reversed(history_rows[-25:])),
    }


def print_cli_summary(stats: Dict[str, Any]) -> None:
    """Print a compact outreach summary to the terminal."""
    print("\n" + "=" * 54)
    print("  OUTREACH ANALYTICS SUMMARY")
    print("=" * 54)
    print(f"  Scraped Recruiters : {stats['total_scraped']} ({stats['pending_leads']} pending)")
    print(f"  Emails Sent        : {stats['sent']} (Delivery: {stats['delivery_rate']}%)")
    print(f"  Emails Failed      : {stats['failed']}")
    print(f"  Replies Detected   : {stats['replied']} (Reply Rate: {stats['reply_rate']}%)")
    print(f"  Follow-Ups Sent    : {stats['followups_sent']} ({stats['followup_rate']}% of sent)")
    print("=" * 54)

    if stats["by_candidate"]:
        print("\n  By Candidate:")
        for name, c in stats["by_candidate"].items():
            print(
                f"   - {name:<20} | Sent: {c['sent']:<3} | Replied: {c['replied']:<3} "
                f"({c['reply_rate']}%) | Follow-ups: {c['followups']}"
            )
    print()


def _render_breakdown_rows(data: Dict[str, Dict[str, Any]]) -> str:
    if not data:
        return '<tr><td colspan="6" class="empty">No data recorded yet.</td></tr>'

    rows_html: List[str] = []
    for label, m in sorted(data.items(), key=lambda x: x[1]["sent"], reverse=True):
        rows_html.append(
            "<tr>"
            f"<td><strong>{html.escape(label)}</strong></td>"
            f"<td>{m['sent']}</td>"
            f"<td>{m['failed']}</td>"
            f"<td>{m['replied']}</td>"
            f"<td>{m['followups']}</td>"
            f"<td><span class='pill pill-accent'>{m['reply_rate']}%</span></td>"
            "</tr>"
        )
    return "\n".join(rows_html)


def _render_recent_rows(recent_rows: List[Dict[str, str]]) -> str:
    if not recent_rows:
        return '<tr><td colspan="6" class="empty">No outreach history yet.</td></tr>'

    rows_html: List[str] = []
    for row in recent_rows:
        status = str(row.get("email_sent_status", "")).strip().lower()
        status_cls = "pill-ok" if status == "sent" else "pill-err"
        replied_html = (
            "<span class='pill pill-ok'>Replied</span>"
            if _is_truthy(row.get("replied"))
            else "<span class='pill pill-muted'>Waiting</span>"
        )
        f_count = _safe_int(row.get("followup_count"))
        followup_html = (
            f"<span class='pill pill-warn'>{f_count} sent</span>"
            if f_count > 0
            else "<span class='pill pill-muted'>0</span>"
        )

        rows_html.append(
            "<tr>"
            f"<td>{html.escape(str(row.get('recruiter_name', '') or '—'))}</td>"
            f"<td class='mono'>{html.escape(str(row.get('recruiter_email', '')))}</td>"
            f"<td>{html.escape(str(row.get('candidate', '')))}</td>"
            f"<td>{html.escape(str(row.get('role', '')))}</td>"
            f"<td><span class='pill {status_cls}'>{html.escape(status or 'unknown')}</span></td>"
            f"<td>{replied_html} {followup_html}</td>"
            "</tr>"
        )
    return "\n".join(rows_html)


def generate_html_report(
    stats: Dict[str, Any],
    output_path: Path = DEFAULT_REPORT_PATH,
) -> Path:
    """Write a dark-themed HTML analytics dashboard and return its path."""
    output_path = Path(output_path)

    candidate_rows = _render_breakdown_rows(stats["by_candidate"])
    role_rows = _render_breakdown_rows(stats["by_role"])
    recent_rows = _render_recent_rows(stats["recent_rows"])

    page = f"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0" />
  <title>Outreach Automation — Analytics Dashboard</title>
  <style>
    :root {{
      --bg: #0b1020;
      --panel: #131a2e;
      --panel-alt: #18223b;
      --border: #253252;
      --text: #e6edf7;
      --muted: #93a4c3;
      --accent: #38bdf8;
      --ok: #34d399;
      --warn: #fbbf24;
      --err: #f87171;
    }}
    * {{ box-sizing: border-box; }}
    body {{
      margin: 0;
      padding: 28px;
      background: var(--bg);
      color: var(--text);
      font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif;
      line-height: 1.5;
    }}
    .container {{ max-width: 1180px; margin: 0 auto; }}
    header {{
      display: flex;
      justify-content: space-between;
      align-items: flex-end;
      flex-wrap: wrap;
      gap: 12px;
      margin-bottom: 24px;
      border-bottom: 1px solid var(--border);
      padding-bottom: 16px;
    }}
    h1 {{ margin: 0; font-size: 1.65rem; letter-spacing: -0.02em; }}
    .meta {{ color: var(--muted); font-size: 0.9rem; }}
    .kpi-grid {{
      display: grid;
      grid-template-columns: repeat(auto-fit, minmax(200px, 1fr));
      gap: 16px;
      margin-bottom: 24px;
    }}
    .card {{
      background: var(--panel);
      border: 1px solid var(--border);
      border-radius: 12px;
      padding: 18px 20px;
    }}
    .kpi-label {{
      color: var(--muted);
      font-size: 0.82rem;
      text-transform: uppercase;
      letter-spacing: 0.06em;
    }}
    .kpi-value {{
      font-size: 2rem;
      font-weight: 700;
      margin-top: 6px;
    }}
    .kpi-sub {{
      color: var(--muted);
      font-size: 0.85rem;
      margin-top: 4px;
    }}
    .accent {{ color: var(--accent); }}
    .ok {{ color: var(--ok); }}
    .warn {{ color: var(--warn); }}
    .err {{ color: var(--err); }}
    .bars {{
      display: grid;
      grid-template-columns: repeat(auto-fit, minmax(280px, 1fr));
      gap: 16px;
      margin-bottom: 24px;
    }}
    .bar-head {{
      display: flex;
      justify-content: space-between;
      font-size: 0.9rem;
      margin-bottom: 8px;
    }}
    .track {{
      height: 10px;
      background: var(--panel-alt);
      border-radius: 999px;
      overflow: hidden;
    }}
    .fill {{ height: 100%; border-radius: 999px; }}
    .fill-ok {{ background: var(--ok); }}
    .fill-accent {{ background: var(--accent); }}
    .fill-warn {{ background: var(--warn); }}
    .grid-2 {{
      display: grid;
      grid-template-columns: repeat(auto-fit, minmax(460px, 1fr));
      gap: 16px;
      margin-bottom: 24px;
    }}
    h2 {{
      margin: 0 0 14px 0;
      font-size: 1.05rem;
      color: var(--text);
    }}
    .table-wrap {{ overflow-x: auto; }}
    table {{
      width: 100%;
      border-collapse: collapse;
      font-size: 0.9rem;
    }}
    th, td {{
      text-align: left;
      padding: 10px 12px;
      border-bottom: 1px solid var(--border);
    }}
    th {{
      color: var(--muted);
      font-weight: 600;
      font-size: 0.78rem;
      text-transform: uppercase;
      letter-spacing: 0.05em;
    }}
    tr:last-child td {{ border-bottom: none; }}
    .mono {{ font-family: ui-monospace, SFMono-Regular, Consolas, monospace; font-size: 0.84rem; }}
    .empty {{ text-align: center; color: var(--muted); padding: 20px; }}
    .pill {{
      display: inline-block;
      padding: 2px 9px;
      border-radius: 999px;
      font-size: 0.76rem;
      font-weight: 600;
    }}
    .pill-ok {{ background: rgba(52, 211, 153, 0.16); color: var(--ok); }}
    .pill-err {{ background: rgba(248, 113, 113, 0.16); color: var(--err); }}
    .pill-warn {{ background: rgba(251, 191, 36, 0.16); color: var(--warn); }}
    .pill-accent {{ background: rgba(56, 189, 248, 0.16); color: var(--accent); }}
    .pill-muted {{ background: rgba(147, 164, 195, 0.14); color: var(--muted); }}
  </style>
</head>
<body>
  <div class="container">
    <header>
      <div>
        <h1>C2C Outreach Analytics</h1>
        <div class="meta">Generated on {html.escape(stats['generated_at'])}</div>
      </div>
      <div class="meta">Sources: recruiters.csv &amp; email_sent_history.csv</div>
    </header>

    <section class="kpi-grid">
      <div class="card">
        <div class="kpi-label">Emails Sent</div>
        <div class="kpi-value accent">{stats['sent']}</div>
        <div class="kpi-sub">{stats['total_attempts']} total attempts</div>
      </div>
      <div class="card">
        <div class="kpi-label">Replies</div>
        <div class="kpi-value ok">{stats['replied']}</div>
        <div class="kpi-sub">{stats['reply_rate']}% reply rate</div>
      </div>
      <div class="card">
        <div class="kpi-label">Follow-Ups Sent</div>
        <div class="kpi-value warn">{stats['followups_sent']}</div>
        <div class="kpi-sub">{stats['followup_rate']}% of sent emails</div>
      </div>
      <div class="card">
        <div class="kpi-label">Failed Sends</div>
        <div class="kpi-value err">{stats['failed']}</div>
        <div class="kpi-sub">{stats['delivery_rate']}% delivery rate</div>
      </div>
      <div class="card">
        <div class="kpi-label">Scraped Leads</div>
        <div class="kpi-value">{stats['total_scraped']}</div>
        <div class="kpi-sub">{stats['pending_leads']} pending outreach</div>
      </div>
    </section>

    <section class="bars">
      <div class="card">
        <div class="bar-head"><span>Delivery Success</span><strong>{stats['delivery_rate']}%</strong></div>
        <div class="track"><div class="fill fill-accent" style="width: {min(stats['delivery_rate'], 100)}%"></div></div>
      </div>
      <div class="card">
        <div class="bar-head"><span>Reply Rate</span><strong>{stats['reply_rate']}%</strong></div>
        <div class="track"><div class="fill fill-ok" style="width: {min(stats['reply_rate'], 100)}%"></div></div>
      </div>
      <div class="card">
        <div class="bar-head"><span>Follow-Up Coverage</span><strong>{stats['followup_rate']}%</strong></div>
        <div class="track"><div class="fill fill-warn" style="width: {min(stats['followup_rate'], 100)}%"></div></div>
      </div>
    </section>

    <section class="grid-2">
      <div class="card">
        <h2>Performance by Candidate</h2>
        <div class="table-wrap">
          <table>
            <thead>
              <tr><th>Candidate</th><th>Sent</th><th>Failed</th><th>Replied</th><th>Follow-Ups</th><th>Reply %</th></tr>
            </thead>
            <tbody>{candidate_rows}</tbody>
          </table>
        </div>
      </div>
      <div class="card">
        <h2>Performance by Role</h2>
        <div class="table-wrap">
          <table>
            <thead>
              <tr><th>Role</th><th>Sent</th><th>Failed</th><th>Replied</th><th>Follow-Ups</th><th>Reply %</th></tr>
            </thead>
            <tbody>{role_rows}</tbody>
          </table>
        </div>
      </div>
    </section>

    <section class="card">
      <h2>Recent Outreach Activity (Last 25)</h2>
      <div class="table-wrap">
        <table>
          <thead>
            <tr><th>Recruiter</th><th>Email</th><th>Candidate</th><th>Role</th><th>Status</th><th>Engagement</th></tr>
          </thead>
          <tbody>{recent_rows}</tbody>
        </table>
      </div>
    </section>
  </div>
</body>
</html>
"""
    output_path.write_text(page, encoding="utf-8")
    return output_path


def run_analytics(
    output_path: Path = DEFAULT_REPORT_PATH,
    open_browser: bool = False,
) -> Path:
    """Compute stats, print terminal summary, export HTML dashboard, and optionally open it."""
    stats = compute_stats()
    print_cli_summary(stats)
    report_path = generate_html_report(stats, output_path=output_path)
    print(f"[ANALYTICS] Dashboard saved to: {report_path.resolve()}")
    if open_browser:
        webbrowser.open(report_path.resolve().as_uri())
    return report_path