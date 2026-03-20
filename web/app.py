"""
Claude Code Conversation Viewer — FastAPI backend
Reads ~/.claude/projects/**/*.jsonl transcripts directly.

Run: python web/app.py
Then open: http://localhost:7842
"""

from fastapi import FastAPI, HTTPException
from fastapi.responses import HTMLResponse
import json, os, glob, uvicorn, datetime

app = FastAPI(title="Claude Code Viewer")

PROJECTS_DIR = os.path.expanduser("~/.claude/projects")
CONFIG_PATH  = os.path.expanduser("~/.claude-otel/config.json")

# ── Claude plan definitions ───────────────────────────────────────────────────
# Primary window: 5-hour rolling (Claude's core rate-limit mechanism)
# Secondary window: daily rolling (Pro) or weekly rolling (Max)
# Dollar limits are Anthropic's best-effort estimates — not officially published.
PLANS = {
    "pro": {
        "label": "Claude Pro",
        "rolling_5h_usd":   10.0,   # ~5-hour rolling limit
        "secondary_label":  "Weekly rolling",
        "secondary_hours":  168,
        "secondary_usd":    40.0,
    },
    "max5x": {
        "label": "Claude Max (5×)",
        "rolling_5h_usd":   50.0,
        "secondary_label":  "Weekly rolling",
        "secondary_hours":  168,
        "secondary_usd":    200.0,
    },
    "max20x": {
        "label": "Claude Max (20×)",
        "rolling_5h_usd":   200.0,
        "secondary_label":  "Weekly rolling",
        "secondary_hours":  168,
        "secondary_usd":    800.0,
    },
}

def load_plan() -> str:
    try:
        with open(CONFIG_PATH) as f:
            return json.load(f).get("plan", "pro")
    except Exception:
        return "pro"

def save_plan(plan: str):
    os.makedirs(os.path.dirname(CONFIG_PATH), exist_ok=True)
    data = {}
    try:
        with open(CONFIG_PATH) as f:
            data = json.load(f)
    except Exception:
        pass
    data["plan"] = plan
    with open(CONFIG_PATH, "w") as f:
        json.dump(data, f, indent=2)

# ── Cost model ($ per million tokens) ────────────────────────────────────────
PRICING = {
    "claude-sonnet-4-6":          {"input": 3.00,  "output": 15.00, "cache_read": 0.30, "cache_1h": 3.75,  "cache_5m": 1.50},
    "claude-opus-4-6":            {"input": 15.00, "output": 75.00, "cache_read": 1.50, "cache_1h": 18.75, "cache_5m": 7.50},
    "claude-haiku-4-5-20251001":  {"input": 0.80,  "output": 4.00,  "cache_read": 0.08, "cache_1h": 1.00,  "cache_5m": 0.50},
}
DEFAULT_PRICE = {"input": 3.00, "output": 15.00, "cache_read": 0.30, "cache_1h": 3.75, "cache_5m": 1.50}


def calc_cost(usage: dict, model: str = "") -> float:
    p = PRICING.get(model, DEFAULT_PRICE)
    cache = usage.get("cache_creation", {}) or {}
    return (
        usage.get("input_tokens", 0)              * p["input"]      / 1_000_000 +
        usage.get("output_tokens", 0)             * p["output"]     / 1_000_000 +
        usage.get("cache_read_input_tokens", 0)   * p["cache_read"] / 1_000_000 +
        cache.get("ephemeral_1h_input_tokens", 0) * p["cache_1h"]   / 1_000_000 +
        cache.get("ephemeral_5m_input_tokens", 0) * p["cache_5m"]   / 1_000_000
    )


# ── Session listing ───────────────────────────────────────────────────────────

def scan_session(jsonl_file: str, project: str) -> dict:
    session_id = os.path.basename(jsonl_file).replace(".jsonl", "")
    first_msg = ""
    cwd = ""
    model = ""
    first_ts = last_ts = None
    total_cost = total_input = total_output = total_cache_read = total_cache_write = 0
    turns = 0

    try:
        with open(jsonl_file) as f:
            for line in f:
                try:
                    r = json.loads(line.strip())
                    t = r.get("type")
                    ts = r.get("timestamp", "")
                    if ts:
                        if not first_ts: first_ts = ts
                        last_ts = ts

                    if t == "user":
                        cwd = cwd or r.get("cwd", "")
                        if not first_msg:
                            c = r.get("message", {}).get("content", "")
                            if isinstance(c, str):
                                first_msg = c[:120]
                            elif isinstance(c, list):
                                for item in c:
                                    if isinstance(item, dict) and item.get("type") == "text":
                                        first_msg = item.get("text", "")[:120]
                                        break

                    if t == "assistant":
                        msg = r.get("message", {})
                        usage = msg.get("usage", {}) or {}
                        m = msg.get("model", "")
                        if m: model = m
                        total_cost += r.get("costUSD") or calc_cost(usage, model)
                        total_input += usage.get("input_tokens", 0)
                        total_output += usage.get("output_tokens", 0)
                        total_cache_read += usage.get("cache_read_input_tokens", 0)
                        cc = usage.get("cache_creation", {}) or {}
                        total_cache_write += cc.get("ephemeral_1h_input_tokens", 0) + cc.get("ephemeral_5m_input_tokens", 0)
                        turns += 1
                except Exception:
                    pass
    except Exception:
        pass

    return {
        "session_id": session_id,
        "project": project,
        "file": jsonl_file,
        "first_message": first_msg or "(empty)",
        "cwd": cwd,
        "model": model,
        "total_cost": round(total_cost, 6),
        "total_input_tokens": total_input,
        "total_output_tokens": total_output,
        "total_cache_read": total_cache_read,
        "total_cache_write": total_cache_write,
        "turns": turns,
        "started_at": first_ts,
        "ended_at": last_ts,
    }


@app.get("/api/quota")
def get_quota(plan: str = ""):
    """Rolling usage windows matching Claude's rate-limit model."""
    if not os.path.exists(PROJECTS_DIR):
        return {}

    plan_key = plan or load_plan()
    if plan_key not in PLANS:
        plan_key = "pro"
    p = PLANS[plan_key]

    now = datetime.datetime.utcnow()
    rolling_5h_start  = now - datetime.timedelta(hours=5)
    secondary_start   = now - datetime.timedelta(hours=p["secondary_hours"])

    empty = lambda: {"cost": 0.0, "input": 0, "output": 0, "cache_read": 0, "turns": 0}
    buckets = {"rolling_5h": empty(), "secondary": empty(), "all": empty()}

    for project_dir in os.listdir(PROJECTS_DIR):
        project_path = os.path.join(PROJECTS_DIR, project_dir)
        if not os.path.isdir(project_path):
            continue
        for jsonl_file in glob.glob(os.path.join(project_path, "*.jsonl")):
            try:
                with open(jsonl_file) as f:
                    model = ""
                    for line in f:
                        try:
                            r = json.loads(line.strip())
                            if r.get("type") != "assistant":
                                continue
                            ts_str = r.get("timestamp", "")
                            if not ts_str:
                                continue
                            ts = datetime.datetime.fromisoformat(ts_str.replace("Z", "+00:00")).replace(tzinfo=None)
                            msg   = r.get("message", {})
                            m     = msg.get("model", "")
                            if m: model = m
                            usage = msg.get("usage", {}) or {}
                            cost  = r.get("costUSD") or calc_cost(usage, model)
                            inp   = usage.get("input_tokens", 0)
                            out   = usage.get("output_tokens", 0)
                            cr    = usage.get("cache_read_input_tokens", 0)

                            for key, cutoff in (("all", None), ("secondary", secondary_start), ("rolling_5h", rolling_5h_start)):
                                if cutoff is None or ts >= cutoff:
                                    buckets[key]["cost"]       += cost
                                    buckets[key]["input"]      += inp
                                    buckets[key]["output"]     += out
                                    buckets[key]["cache_read"] += cr
                                    buckets[key]["turns"]      += 1
                        except Exception:
                            pass
            except Exception:
                pass

    for b in buckets.values():
        b["cost"] = round(b["cost"], 6)

    def pct(used, limit):
        return min(100, round(used / limit * 100, 1)) if limit else 0

    return {
        "plan_key":  plan_key,
        "plan":      p,
        "buckets":   buckets,
        "pct": {
            "rolling_5h": pct(buckets["rolling_5h"]["cost"], p["rolling_5h_usd"]),
            "secondary":  pct(buckets["secondary"]["cost"],  p["secondary_usd"]),
        },
        "windows": {
            "rolling_5h_since": rolling_5h_start.isoformat(),
            "secondary_since":  secondary_start.isoformat(),
        },
        "computed_at": now.isoformat(),
    }


@app.post("/api/quota/plan")
def set_plan(body: dict):
    plan = body.get("plan", "pro")
    if plan not in PLANS:
        plan = "pro"
    save_plan(plan)
    return {"plan": plan}


@app.get("/api/sessions")
def list_sessions():
    if not os.path.exists(PROJECTS_DIR):
        return []

    sessions = []
    for project_dir in os.listdir(PROJECTS_DIR):
        project_path = os.path.join(PROJECTS_DIR, project_dir)
        if not os.path.isdir(project_path):
            continue
        for jsonl_file in sorted(glob.glob(os.path.join(project_path, "*.jsonl")), reverse=True):
            sessions.append(scan_session(jsonl_file, project_dir))

    sessions.sort(key=lambda s: s.get("started_at") or "", reverse=True)
    return sessions


# ── Transcript parsing ────────────────────────────────────────────────────────

@app.get("/api/sessions/{session_id}")
def get_session(session_id: str):
    # Find the file
    jsonl_file = None
    for project_dir in os.listdir(PROJECTS_DIR):
        candidate = os.path.join(PROJECTS_DIR, project_dir, session_id + ".jsonl")
        if os.path.exists(candidate):
            jsonl_file = candidate
            break

    if not jsonl_file:
        raise HTTPException(status_code=404, detail="Session not found")

    turns = []
    tool_inputs: dict = {}   # tool_use_id -> {name, input}
    seen_uuids: set  = set() # track which assistant uuids we've counted cost for
    session_meta = {}

    with open(jsonl_file) as f:
        for line in f:
            try:
                r = json.loads(line.strip())
                t = r.get("type")

                if t == "user":
                    if not session_meta:
                        session_meta = {
                            "cwd": r.get("cwd", ""),
                            "session_id": r.get("sessionId", session_id),
                            "version": r.get("version", ""),
                        }
                    content = r.get("message", {}).get("content", "")
                    ts = r.get("timestamp", "")
                    uuid = r.get("uuid", "")

                    if isinstance(content, str) and content.strip():
                        turns.append({"type": "user", "timestamp": ts, "uuid": uuid, "text": content})

                    elif isinstance(content, list):
                        text_parts = []
                        for c in content:
                            if not isinstance(c, dict):
                                continue
                            if c.get("type") == "text":
                                text_parts.append(c.get("text", ""))
                            elif c.get("type") == "tool_result":
                                tid = c.get("tool_use_id", "")
                                info = tool_inputs.get(tid, {})
                                rc = c.get("content", "")
                                if isinstance(rc, list):
                                    rc = "\n".join(x.get("text", "") for x in rc if isinstance(x, dict))
                                turns.append({
                                    "type": "tool_result",
                                    "timestamp": ts,
                                    "tool_use_id": tid,
                                    "tool_name": info.get("name", ""),
                                    "tool_input": info.get("input", {}),
                                    "output": rc,
                                    "is_error": c.get("is_error", False),
                                })
                        if text_parts:
                            turns.append({"type": "user", "timestamp": ts, "uuid": uuid, "text": "\n".join(text_parts)})

                elif t == "assistant":
                    msg = r.get("message", {})
                    usage = msg.get("usage", {}) or {}
                    model = msg.get("model", "")
                    cost = r.get("costUSD") or calc_cost(usage, model)
                    ts = r.get("timestamp", "")
                    uuid = r.get("uuid", "")

                    # Attach cost/usage only on the first content block of this
                    # assistant message to avoid double-counting across blocks.
                    is_first = uuid not in seen_uuids
                    seen_uuids.add(uuid)

                    usage_summary = {
                        "input_tokens": usage.get("input_tokens", 0) if is_first else 0,
                        "output_tokens": usage.get("output_tokens", 0) if is_first else 0,
                        "cache_read_input_tokens": usage.get("cache_read_input_tokens", 0) if is_first else 0,
                        "cache_creation_input_tokens": (usage.get("cache_creation", {}) or {}).get("ephemeral_1h_input_tokens", 0) if is_first else 0,
                        "cost_usd": round(cost, 6) if is_first else 0,
                        "model": model,
                    }

                    for c in (msg.get("content") or []):
                        if not isinstance(c, dict):
                            continue
                        ctype = c.get("type")

                        if ctype == "text":
                            turns.append({
                                "type": "assistant_text",
                                "timestamp": ts, "uuid": uuid,
                                "text": c.get("text", ""),
                                "usage": usage_summary,
                            })
                        elif ctype == "thinking":
                            turns.append({
                                "type": "thinking",
                                "timestamp": ts, "uuid": uuid,
                                "text": c.get("thinking", ""),
                            })
                        elif ctype == "tool_use":
                            tid = c.get("id", "")
                            tool_inputs[tid] = {"name": c.get("name", ""), "input": c.get("input", {})}
                            turns.append({
                                "type": "tool_use",
                                "timestamp": ts, "uuid": uuid,
                                "tool_use_id": tid,
                                "tool_name": c.get("name", ""),
                                "tool_input": c.get("input", {}),
                                "usage": usage_summary,
                            })

            except Exception:
                pass

    # Totals
    total_cost = sum(t.get("usage", {}).get("cost_usd", 0) for t in turns if "usage" in t)
    total_input = sum(t.get("usage", {}).get("input_tokens", 0) for t in turns if "usage" in t)
    total_output = sum(t.get("usage", {}).get("output_tokens", 0) for t in turns if "usage" in t)
    total_cache_read = sum(t.get("usage", {}).get("cache_read_input_tokens", 0) for t in turns if "usage" in t)

    return {
        "session_id": session_id,
        "meta": session_meta,
        "turns": turns,
        "totals": {
            "cost_usd": round(total_cost, 6),
            "input_tokens": total_input,
            "output_tokens": total_output,
            "cache_read_tokens": total_cache_read,
            "total_tokens": total_input + total_output,
        }
    }


# ── Serve frontend ────────────────────────────────────────────────────────────

@app.get("/", response_class=HTMLResponse)
def root():
    html_path = os.path.join(os.path.dirname(__file__), "index.html")
    with open(html_path) as f:
        return f.read()


if __name__ == "__main__":
    print("Claude Code Viewer → http://localhost:7842")
    uvicorn.run(app, host="0.0.0.0", port=7842, log_level="warning")
