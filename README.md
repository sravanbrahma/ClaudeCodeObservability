# Claude Code Observability

A lightweight observability app for [Claude Code](https://claude.ai/code) that captures full conversation transcripts, tool inputs/outputs, API token usage, and cost — displayed in a clean web UI with rolling quota tracking.

---

## Features

- **Full conversation viewer** — user messages, assistant responses, thinking blocks, tool calls with inputs/outputs
- **Per-turn cost & token breakdown** — input, output, cache read, cache write tokens
- **Rolling quota panel** — 5-hour and weekly rolling usage vs plan limits (Pro / Max 5× / Max 20×)
- **Session browser** — search across all Claude Code sessions with cost summary
- **OTel collector** — OTLP HTTP receiver that stores metrics to SQLite
- **Hook script** — captures tool-level events (session start/end, tool use/failure)
- **CLI dashboard** — terminal view of usage stats via `rich`

---

## Requirements

### Python Version

Python **3.8 or higher** is required.

### Dependencies

```
fastapi>=0.111.0
uvicorn>=0.29.0
flask>=3.0.0
rich>=13.0.0
```

---

## Installation

**1. Clone the repo**
```bash
git clone https://github.com/sravanbrahma/ClaudeCodeObservability.git
cd ClaudeCodeObservability
```

**2. (Optional) Create a virtual environment**
```bash
python3 -m venv venv
source venv/bin/activate
```

**3. Install dependencies**
```bash
pip3 install -r requirements.txt
```

**4. Run the one-time setup** (configures Claude Code hooks)
```bash
bash setup.sh
```

**5. Add environment variables to your shell profile** (`~/.zshrc` or `~/.bashrc`)
```bash
export CLAUDE_CODE_ENABLE_TELEMETRY=1
export OTEL_METRICS_EXPORTER=otlp
export OTEL_LOGS_EXPORTER=otlp
export OTEL_EXPORTER_OTLP_PROTOCOL=http/json
export OTEL_EXPORTER_OTLP_ENDPOINT=http://localhost:4318
```

Then reload:
```bash
source ~/.zshrc
```

---

## Running

### Web UI (recommended)

```bash
python3 web/app.py
```

Open your browser at:

```
http://localhost:7842
```

### OTel Collector (optional — for native telemetry from Claude Code)

Run this in a separate terminal before starting Claude Code:

```bash
python3 collector.py
```

### CLI Dashboard

```bash
python3 dashboard.py
```

---

## Project Structure

```
ClaudeCodeObservability/
├── web/
│   ├── app.py          # FastAPI backend — reads transcripts, serves UI
│   └── index.html      # Single-file frontend (HTML + CSS + JS)
├── collector.py        # OTLP HTTP receiver (port 4318) → SQLite
├── hook.py             # Claude Code hook script (tool/session events)
├── dashboard.py        # Terminal dashboard (rich tables)
├── setup.sh            # One-time setup: hooks + env var instructions
└── requirements.txt
```

---

## How It Works

```
Claude Code
  ├── Built-in OTel ──────► collector.py :4318  ┐
  │   (cost, tokens per API call)                ├─► ~/.claude-otel/metrics.db
  └── Hooks ──────────────► hook.py             ┘
      (tool calls, sessions)
                │
                ▼
          web/app.py  ←── reads ~/.claude/projects/**/*.jsonl directly
                │
                ▼
        http://localhost:7842
```

The web UI reads Claude Code's transcript files directly — no configuration needed beyond running the server. New sessions appear automatically.

---

## Data Storage

| File | Contents |
|---|---|
| `~/.claude/projects/**/*.jsonl` | Claude Code transcripts (read-only) |
| `~/.claude-otel/metrics.db` | SQLite — OTel metrics + hook events |
| `~/.claude-otel/config.json` | Selected plan (Pro / Max 5× / Max 20×) |

---

## Quota Plans

The quota panel shows rolling usage vs estimated plan limits. Select your plan in the UI:

| Plan | 5-hour rolling | Weekly rolling |
|---|---|---|
| Claude Pro | ~$10 | ~$40 |
| Claude Max 5× | ~$50 | ~$200 |
| Claude Max 20× | ~$200 | ~$800 |

> ⚠️ Limits are estimates — Anthropic does not publish exact quota values.
