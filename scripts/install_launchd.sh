#!/usr/bin/env bash
# Install the bot as a macOS login agent (starts at login, restarts on crash).
set -euo pipefail
DIR="$(cd "$(dirname "$0")/.." && pwd)"
DEST="$HOME/Library/LaunchAgents/com.jobdigest.bot.plist"
[ -x "$DIR/.venv/bin/python" ] || { echo "Create the venv first (see README)"; exit 1; }
[ -f "$DIR/.env" ] || { echo "Create .env first (cp .env.example .env)"; exit 1; }
mkdir -p "$HOME/Library/LaunchAgents" "$DIR/data"
sed "s#__PROJECT_DIR__#$DIR#g" "$DIR/launchd/com.jobdigest.bot.plist.template" > "$DEST"
launchctl bootout "gui/$(id -u)" "$DEST" 2>/dev/null || true
launchctl bootstrap "gui/$(id -u)" "$DEST"
echo "Installed. Logs: $DIR/data/bot.log"
echo "Stop:    launchctl bootout gui/$(id -u) $DEST"
