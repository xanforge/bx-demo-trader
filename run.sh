#!/usr/bin/env bash
# Fallback persistent runner when systemd user bus is unavailable.
# Usage: ./run.sh [start|stop|status|restart]
set -euo pipefail
DIR="$(cd "$(dirname "$0")" && pwd)"
PIDFILE="$DIR/.bot.pid"; LOG="$DIR/bot.log"
case "${1:-start}" in
  stop)
    [ -f "$PIDFILE" ] && kill "$(cat "$PIDFILE")" 2>/dev/null || true
    rm -f "$PIDFILE"; echo "stopped" ;;
  status)
    if [ -f "$PIDFILE" ] && kill -0 "$(cat "$PIDFILE")" 2>/dev/null; then
      echo "running pid $(cat "$PIDFILE")"; tail -5 "$LOG" 2>/dev/null || true
    else echo "not running"; fi ;;
  restart) bash "$DIR/run.sh" stop; bash "$DIR/run.sh" start ;;
  start)
    [ -f "$DIR/.env" ] && chmod 600 "$DIR/.env" || true  # token via Secure Vault surrogate
    if [ -f "$PIDFILE" ] && kill -0 "$(cat "$PIDFILE")" 2>/dev/null; then
      echo "already running pid $(cat "$PIDFILE")"; exit 0; fi
    nohup python3 "$DIR/telegram_bot.py" >>"$LOG" 2>&1 &
    echo $! > "$PIDFILE"; sleep 2
    kill -0 "$(cat "$PIDFILE")" && echo "started pid $(cat "$PIDFILE") — log: $LOG" ;;
esac
