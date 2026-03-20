"""
Claude Code Hook Script
Captures tool-level events (PostToolUse, PostToolUseFailure, SessionStart, SessionEnd)
and writes directly to SQLite — filling the gaps that OTel metrics don't cover.

Claude Code calls this script for every hook event, passing JSON on stdin.
"""

import json, sys, sqlite3, os, datetime

DB = os.path.expanduser("~/.claude-otel/metrics.db")


def get_db():
    os.makedirs(os.path.dirname(DB), exist_ok=True)
    conn = sqlite3.connect(DB)
    conn.executescript("""
        CREATE TABLE IF NOT EXISTS tool_uses (
            id          INTEGER PRIMARY KEY AUTOINCREMENT,
            timestamp   TEXT,
            session_id  TEXT,
            tool_name   TEXT,
            success     INTEGER DEFAULT 1,
            duration_ms INTEGER
        );
        CREATE TABLE IF NOT EXISTS sessions (
            session_id  TEXT PRIMARY KEY,
            started_at  TEXT,
            ended_at    TEXT,
            cwd         TEXT
        );
    """)
    conn.commit()
    return conn


def now_iso():
    return datetime.datetime.utcnow().isoformat()


def main():
    try:
        event = json.load(sys.stdin)
    except Exception:
        sys.exit(0)

    hook = event.get("hook_event_name", "")
    session_id = event.get("session_id", "unknown")
    cwd = event.get("cwd", "")

    conn = get_db()

    if hook == "SessionStart":
        conn.execute(
            "INSERT OR IGNORE INTO sessions (session_id, started_at, cwd) VALUES (?,?,?)",
            (session_id, now_iso(), cwd)
        )

    elif hook == "SessionEnd":
        conn.execute(
            "UPDATE sessions SET ended_at=? WHERE session_id=?",
            (now_iso(), session_id)
        )

    elif hook == "PostToolUse":
        result = event.get("tool_result", {})
        duration = result.get("duration_ms") if isinstance(result, dict) else None
        conn.execute(
            "INSERT INTO tool_uses (timestamp, session_id, tool_name, success, duration_ms) VALUES (?,?,?,1,?)",
            (now_iso(), session_id, event.get("tool_name", ""), duration)
        )

    elif hook == "PostToolUseFailure":
        conn.execute(
            "INSERT INTO tool_uses (timestamp, session_id, tool_name, success, duration_ms) VALUES (?,?,?,0,NULL)",
            (now_iso(), session_id, event.get("tool_name", ""))
        )

    conn.commit()
    conn.close()


if __name__ == "__main__":
    main()
