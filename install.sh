#!/bin/zsh
# Install agent-ram-saver as a launchd user agent so the dashboard is always
# running at login — no need to start the server manually.
#
#   ./install.sh            install + start
#   ./install.sh uninstall  stop + remove
set -euo pipefail

LABEL="com.kaiser-data.agent-ram-saver"
LEGACY_LABEL="com.ramman.dashboard"  # pre-1.1 name; removed on (un)install
PLIST="$HOME/Library/LaunchAgents/$LABEL.plist"
SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
PYTHON="$(command -v python3 || true)"
LOG="$HOME/Library/Logs/agent-ram-saver.log"
DOMAIN="gui/$(id -u)"

case "${1:-install}" in
  install|uninstall) ;;
  *) echo "usage: $0 [install|uninstall]" >&2; exit 2 ;;
esac

launchctl bootout "$DOMAIN/$LEGACY_LABEL" 2>/dev/null || true
rm -f "$HOME/Library/LaunchAgents/$LEGACY_LABEL.plist"

if [[ "${1:-}" == "uninstall" ]]; then
  launchctl bootout "$DOMAIN/$LABEL" 2>/dev/null || true
  rm -f "$PLIST"
  echo "agent-ram-saver agent removed."
  exit 0
fi

if [[ -z "$PYTHON" ]]; then
  echo "python3 not found — install it (xcode-select --install) and retry." >&2
  exit 1
fi

mkdir -p "$HOME/Library/LaunchAgents" "$HOME/Library/Logs"
cat > "$PLIST" <<PLIST
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN"
 "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>Label</key><string>$LABEL</string>
  <key>ProgramArguments</key>
  <array>
    <string>$PYTHON</string>
    <string>-m</string>
    <string>ram_manager</string>
  </array>
  <key>WorkingDirectory</key><string>$SCRIPT_DIR</string>
  <key>RunAtLoad</key><true/>
  <key>KeepAlive</key><true/>
  <key>StandardOutPath</key><string>$LOG</string>
  <key>StandardErrorPath</key><string>$LOG</string>
</dict>
</plist>
PLIST

launchctl bootout "$DOMAIN/$LABEL" 2>/dev/null || true
launchctl bootstrap "$DOMAIN" "$PLIST"
echo "agent-ram-saver installed — dashboard at http://127.0.0.1:8765 (starts at every login)."
echo "Logs: $LOG"
