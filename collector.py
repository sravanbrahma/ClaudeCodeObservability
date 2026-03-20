"""
Claude Code OTel Collector
Receives OTLP HTTP (JSON) from Claude Code and stores to SQLite.

Run: python collector.py
"""

from flask import Flask, request, jsonify
import sqlite3, os, datetime, json

DB = os.path.expanduser("~/.claude-otel/metrics.db")
app = Flask(__name__)


# ── Database ──────────────────────────────────────────────────────────────────

def get_db():
    os.makedirs(os.path.dirname(DB), exist_ok=True)
    conn = sqlite3.connect(DB)
    conn.row_factory = sqlite3.Row
    conn.executescript("""
        CREATE TABLE IF NOT EXISTS api_requests (
            id                   INTEGER PRIMARY KEY AUTOINCREMENT,
            timestamp            TEXT,
            session_id           TEXT,
            model                TEXT,
            cost_usd             REAL DEFAULT 0,
            input_tokens         INTEGER DEFAULT 0,
            output_tokens        INTEGER DEFAULT 0,
            cache_read_tokens    INTEGER DEFAULT 0,
            cache_creation_tokens INTEGER DEFAULT 0,
            duration_ms          INTEGER DEFAULT 0
        );
        CREATE TABLE IF NOT EXISTS tool_uses (
            id          INTEGER PRIMARY KEY AUTOINCREMENT,
            timestamp   TEXT,
            session_id  TEXT,
            tool_name   TEXT,
            success     INTEGER DEFAULT 1,
            duration_ms INTEGER
        );
        CREATE TABLE IF NOT EXISTS raw_logs (
            id        INTEGER PRIMARY KEY AUTOINCREMENT,
            timestamp TEXT,
            payload   TEXT
        );
    """)
    conn.commit()
    return conn


# ── OTel helpers ──────────────────────────────────────────────────────────────

def parse_attrs(attrs: list) -> dict:
    """Flatten OTel attribute list → plain dict."""
    out = {}
    for a in attrs:
        key = a.get("key", "")
        val = a.get("value", {})
        if "stringValue" in val:
            out[key] = val["stringValue"]
        elif "intValue" in val:
            out[key] = int(val["intValue"])
        elif "doubleValue" in val:
            out[key] = float(val["doubleValue"])
        elif "boolValue" in val:
            out[key] = val["boolValue"]
    return out


def now_iso():
    return datetime.datetime.utcnow().isoformat()


# ── OTLP endpoints ────────────────────────────────────────────────────────────

@app.route("/v1/metrics", methods=["POST"])
def recv_metrics():
    data = request.get_json(force=True, silent=True) or {}
    conn = get_db()

    for rm in data.get("resourceMetrics", []):
        res_attrs = parse_attrs(rm.get("resource", {}).get("attributes", []))
        session_id = res_attrs.get("session.id", "")

        for sm in rm.get("scopeMetrics", []):
            for metric in sm.get("metrics", []):
                name = metric.get("name", "")
                # Cumulative sums (cost, tokens)
                for dp in metric.get("sum", {}).get("dataPoints", []):
                    attrs = parse_attrs(dp.get("attributes", []))
                    value = dp.get("asDouble", dp.get("asInt", 0))
                    _store_metric(conn, name, value, attrs, session_id)

    conn.commit()
    conn.close()
    return jsonify({"partialSuccess": {}})


@app.route("/v1/logs", methods=["POST"])
def recv_logs():
    data = request.get_json(force=True, silent=True) or {}
    conn = get_db()

    for rl in data.get("resourceLogs", []):
        res_attrs = parse_attrs(rl.get("resource", {}).get("attributes", []))
        session_id = res_attrs.get("session.id", "")

        for sl in rl.get("scopeLogs", []):
            for lr in sl.get("logRecords", []):
                attrs = parse_attrs(lr.get("attributes", []))
                event_name = attrs.get("event.name", "")

                if event_name == "claude_code.api_request" or "cost_usd" in attrs:
                    conn.execute("""
                        INSERT INTO api_requests
                            (timestamp, session_id, model, cost_usd, input_tokens,
                             output_tokens, cache_read_tokens, cache_creation_tokens, duration_ms)
                        VALUES (?,?,?,?,?,?,?,?,?)
                    """, (
                        now_iso(),
                        attrs.get("session.id", session_id),
                        attrs.get("model", ""),
                        attrs.get("cost_usd", 0),
                        attrs.get("input_tokens", 0),
                        attrs.get("output_tokens", 0),
                        attrs.get("cache_read_tokens", 0),
                        attrs.get("cache_creation_tokens", 0),
                        attrs.get("duration_ms", 0),
                    ))
                else:
                    # Store unknown log records for inspection
                    conn.execute(
                        "INSERT INTO raw_logs (timestamp, payload) VALUES (?,?)",
                        (now_iso(), json.dumps(attrs))
                    )

    conn.commit()
    conn.close()
    return jsonify({"partialSuccess": {}})


@app.route("/v1/traces", methods=["POST"])
def recv_traces():
    # Accept but ignore trace data (Claude Code mainly uses metrics/logs)
    return jsonify({"partialSuccess": {}})


@app.route("/health")
def health():
    return jsonify({"status": "ok"})


def _store_metric(conn, name, value, attrs, session_id):
    """Store individual metric data points."""
    token_type = attrs.get("type", "")
    model = attrs.get("model", "")

    if name == "claude_code.cost.usage":
        # Upsert into a daily rollup (simple append for now)
        conn.execute(
            "INSERT INTO api_requests (timestamp, session_id, model, cost_usd) VALUES (?,?,?,?)",
            (now_iso(), session_id, model, value)
        )
    elif name == "claude_code.token.usage":
        col_map = {
            "input": "input_tokens",
            "output": "output_tokens",
            "cacheRead": "cache_read_tokens",
            "cacheCreation": "cache_creation_tokens",
        }
        col = col_map.get(token_type)
        if col:
            conn.execute(
                f"INSERT INTO api_requests (timestamp, session_id, model, {col}) VALUES (?,?,?,?)",
                (now_iso(), session_id, model, int(value))
            )


if __name__ == "__main__":
    print("Claude Code OTel Collector")
    print(f"Listening on http://localhost:4318")
    print(f"Storing metrics to {DB}")
    print()
    app.run(host="0.0.0.0", port=4318, debug=False)
