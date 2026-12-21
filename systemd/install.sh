#!/usr/bin/env bash
# Install + start BX Demo Trader as a persistent user systemd service.
# Prereq: .env beside telegram_bot.py containing TELEGRAM_BOT_TOKEN=...
# (written by assistant from Secure Vault, chmod 600 — never paste token in chat).
set -euo pipefail
DIR="$(cd "$(dirname "$0")/.." && pwd)"
[ -f "$DIR/.env" ] || { echo "Missing $DIR/.env — token not provisioned yet. See DEPLOY.md"; exit 1; }
chmod 600 "$DIR/.env"
python3 "$DIR/telegram_bot.py" --selftest >/dev/null && echo "selftest OK"
if systemctl --user status >/dev/null 2>&1; then
  mkdir -p "$HOME/.config/systemd/user"
  cp "$DIR/systemd/bx-demo-trader.service" "$HOME/.config/systemd/user/"
  systemctl --user daemon-reload
  systemctl --user enable --now bx-demo-trader.service
  sleep 2
  systemctl --user --no-pager status bx-demo-trader.service | head -15
  echo "Logs: journalctl --user -u bx-demo-trader -f"
else
  echo "systemd user bus unavailable on this VM — falling back to run.sh (nohup + pidfile)."
  "$DIR/run.sh"
fi
