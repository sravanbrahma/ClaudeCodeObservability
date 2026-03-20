"""
Claude Code Usage Dashboard
Run: python dashboard.py
"""

import sqlite3, os, sys
from datetime import datetime, timedelta

DB = os.path.expanduser("~/.claude-otel/metrics.db")

try:
    from rich.console import Console
    from rich.table import Table
    from rich import box
    USE_RICH = True
except ImportError:
    USE_RICH = False


def get_db():
    if not os.path.exists(DB):
        print(f"No data yet. Database not found at {DB}")
        print("Make sure the collector is running and Claude Code has sent some data.")
        sys.exit(0)
    conn = sqlite3.connect(DB)
    conn.row_factory = sqlite3.Row
    return conn


def fmt_cost(v):
    return f"${v:.4f}" if v else "$0.0000"


def fmt_tokens(v):
    if not v:
        return "0"
    if v >= 1_000_000:
        return f"{v/1_000_000:.1f}M"
    if v >= 1_000:
        return f"{v/1_000:.1f}K"
    return str(v)


def dashboard():
    conn = get_db()

    # ── Summary ───────────────────────────────────────────────────────────────
    summary = conn.execute("""
        SELECT
            COUNT(*)                        AS requests,
            COALESCE(SUM(cost_usd), 0)      AS total_cost,
            COALESCE(SUM(input_tokens), 0)  AS input_tokens,
            COALESCE(SUM(output_tokens), 0) AS output_tokens,
            COALESCE(SUM(cache_read_tokens), 0)     AS cache_read,
            COALESCE(SUM(cache_creation_tokens), 0) AS cache_write,
            COALESCE(AVG(duration_ms), 0)   AS avg_duration_ms
        FROM api_requests
    """).fetchone()

    today = datetime.utcnow().date().isoformat()
    today_summary = conn.execute("""
        SELECT
            COALESCE(SUM(cost_usd), 0)      AS total_cost,
            COALESCE(SUM(input_tokens), 0)  AS input_tokens,
            COALESCE(SUM(output_tokens), 0) AS output_tokens
        FROM api_requests WHERE DATE(timestamp) = ?
    """, (today,)).fetchone()

    # ── Tool usage ────────────────────────────────────────────────────────────
    tools = conn.execute("""
        SELECT tool_name,
               COUNT(*) AS total,
               SUM(success) AS succeeded,
               COUNT(*) - SUM(success) AS failed,
               ROUND(AVG(CASE WHEN duration_ms IS NOT NULL THEN duration_ms END), 0) AS avg_ms
        FROM tool_uses
        GROUP BY tool_name
        ORDER BY total DESC
        LIMIT 15
    """).fetchall()

    # ── Sessions ──────────────────────────────────────────────────────────────
    sessions = conn.execute("""
        SELECT session_id,
               started_at,
               ended_at,
               cwd,
               ROUND((JULIANDAY(COALESCE(ended_at, datetime('now'))) -
                      JULIANDAY(started_at)) * 86400) AS duration_s
        FROM sessions
        ORDER BY started_at DESC
        LIMIT 10
    """).fetchall()

    # ── Cost by model ─────────────────────────────────────────────────────────
    by_model = conn.execute("""
        SELECT model, COUNT(*) AS reqs,
               SUM(cost_usd) AS cost,
               SUM(input_tokens) AS input_tok,
               SUM(output_tokens) AS output_tok
        FROM api_requests
        WHERE model != ''
        GROUP BY model ORDER BY cost DESC
    """).fetchall()

    conn.close()

    if USE_RICH:
        _render_rich(summary, today_summary, tools, sessions, by_model)
    else:
        _render_plain(summary, today_summary, tools, sessions, by_model)


# ── Rich renderer ─────────────────────────────────────────────────────────────

def _render_rich(summary, today, tools, sessions, by_model):
    c = Console()
    c.print("\n[bold cyan]Claude Code Usage Dashboard[/bold cyan]\n")

    # Summary cards
    t = Table(box=box.SIMPLE_HEAD, show_header=True, header_style="bold")
    t.add_column("Metric", style="dim")
    t.add_column("All Time", justify="right")
    t.add_column("Today", justify="right")
    t.add_row("Total Cost",    fmt_cost(summary["total_cost"]),   fmt_cost(today["total_cost"]))
    t.add_row("API Requests",  str(summary["requests"]),          "—")
    t.add_row("Input Tokens",  fmt_tokens(summary["input_tokens"]), fmt_tokens(today["input_tokens"]))
    t.add_row("Output Tokens", fmt_tokens(summary["output_tokens"]), fmt_tokens(today["output_tokens"]))
    t.add_row("Cache Read",    fmt_tokens(summary["cache_read"]), "—")
    t.add_row("Cache Write",   fmt_tokens(summary["cache_write"]), "—")
    t.add_row("Avg Latency",   f"{summary['avg_duration_ms']:.0f}ms", "—")
    c.print(t)

    if by_model:
        c.print("[bold]Cost by Model[/bold]")
        t2 = Table(box=box.SIMPLE_HEAD, header_style="bold")
        t2.add_column("Model")
        t2.add_column("Requests", justify="right")
        t2.add_column("Cost", justify="right")
        t2.add_column("Input", justify="right")
        t2.add_column("Output", justify="right")
        for r in by_model:
            t2.add_row(r["model"] or "unknown", str(r["reqs"]),
                       fmt_cost(r["cost"]), fmt_tokens(r["input_tok"]), fmt_tokens(r["output_tok"]))
        c.print(t2)

    if tools:
        c.print("[bold]Tool Usage[/bold]")
        t3 = Table(box=box.SIMPLE_HEAD, header_style="bold")
        t3.add_column("Tool")
        t3.add_column("Total", justify="right")
        t3.add_column("Success", justify="right")
        t3.add_column("Failed", justify="right")
        t3.add_column("Avg ms", justify="right")
        for r in tools:
            avg = f"{int(r['avg_ms'])}ms" if r["avg_ms"] else "—"
            t3.add_row(r["tool_name"], str(r["total"]),
                       f"[green]{r['succeeded']}[/green]",
                       f"[red]{r['failed']}[/red]" if r["failed"] else "0",
                       avg)
        c.print(t3)

    if sessions:
        c.print("[bold]Recent Sessions[/bold]")
        t4 = Table(box=box.SIMPLE_HEAD, header_style="bold")
        t4.add_column("Session ID", no_wrap=True)
        t4.add_column("Started")
        t4.add_column("Duration", justify="right")
        t4.add_column("Directory")
        for s in sessions:
            dur = f"{int(s['duration_s'])}s" if s["duration_s"] else "active"
            started = (s["started_at"] or "")[:16]
            cwd = (s["cwd"] or "")[-40:]
            t4.add_row(s["session_id"][:8] + "…", started, dur, cwd)
        c.print(t4)


# ── Plain renderer ────────────────────────────────────────────────────────────

def _render_plain(summary, today, tools, sessions, by_model):
    print("\n=== Claude Code Usage Dashboard ===\n")
    print(f"{'Metric':<20} {'All Time':>12}  {'Today':>12}")
    print("-" * 46)
    print(f"{'Total Cost':<20} {fmt_cost(summary['total_cost']):>12}  {fmt_cost(today['total_cost']):>12}")
    print(f"{'API Requests':<20} {summary['requests']:>12}  {'—':>12}")
    print(f"{'Input Tokens':<20} {fmt_tokens(summary['input_tokens']):>12}  {fmt_tokens(today['input_tokens']):>12}")
    print(f"{'Output Tokens':<20} {fmt_tokens(summary['output_tokens']):>12}  {fmt_tokens(today['output_tokens']):>12}")

    if tools:
        print("\n=== Tool Usage ===")
        print(f"{'Tool':<30} {'Total':>6}  {'OK':>5}  {'Fail':>5}  {'Avg ms':>8}")
        print("-" * 58)
        for r in tools:
            avg = f"{int(r['avg_ms'])}" if r["avg_ms"] else "—"
            print(f"{r['tool_name']:<30} {r['total']:>6}  {r['succeeded']:>5}  {r['failed']:>5}  {avg:>8}")


if __name__ == "__main__":
    dashboard()
