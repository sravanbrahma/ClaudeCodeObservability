#!/bin/bash
# Claude Code OTel Setup
# Run once: bash setup.sh

set -e

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
SETTINGS="$HOME/.claude/settings.json"
HOOK_CMD="python3 $SCRIPT_DIR/hook.py"

echo "=== Claude Code OTel Setup ==="
echo

# 1. Install Python deps
echo "[1/3] Installing Python dependencies..."
pip3 install -q -r "$SCRIPT_DIR/requirements.txt"
echo "      Done."

# 2. Patch ~/.claude/settings.json with hooks
echo "[2/3] Configuring Claude Code hooks..."
mkdir -p "$HOME/.claude"

if [ ! -f "$SETTINGS" ]; then
  echo '{}' > "$SETTINGS"
fi

# Use Python to safely merge hooks into existing settings.json
python3 - <<PYEOF
import json, sys

settings_path = "$SETTINGS"
hook_cmd = "$HOOK_CMD"

with open(settings_path) as f:
    settings = json.load(f)

hooks = settings.setdefault("hooks", {})

for event in ["SessionStart", "SessionEnd", "PostToolUse", "PostToolUseFailure"]:
    entry = {"matcher": "", "hooks": [{"type": "command", "command": hook_cmd}]}
    existing = hooks.setdefault(event, [])
    # Avoid duplicates
    if not any(h.get("hooks", [{}])[0].get("command") == hook_cmd for h in existing):
        existing.append(entry)

with open(settings_path, "w") as f:
    json.dump(settings, f, indent=2)

print("      Hooks added to", settings_path)
PYEOF

# 3. Print env var instructions
echo "[3/3] Add these env vars to your shell profile (~/.zshrc or ~/.bashrc):"
echo
echo "  # Claude Code OpenTelemetry"
echo "  export CLAUDE_CODE_ENABLE_TELEMETRY=1"
echo "  export OTEL_METRICS_EXPORTER=otlp"
echo "  export OTEL_LOGS_EXPORTER=otlp"
echo "  export OTEL_EXPORTER_OTLP_PROTOCOL=http/json"
echo "  export OTEL_EXPORTER_OTLP_ENDPOINT=http://localhost:4318"
echo
echo "=== Setup complete! ==="
echo
echo "To start collecting:"
echo "  1. Run the collector:  python3 $SCRIPT_DIR/collector.py"
echo "  2. Start Claude Code normally — data flows automatically"
echo "  3. View dashboard:     python3 $SCRIPT_DIR/dashboard.py"
