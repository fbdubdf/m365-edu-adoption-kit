#!/bin/sh
# 로컬 확인용: 서버를 백그라운드로 켜고 끈다. 사용법: sh scripts/devserver.sh start|stop|status
set -eu
cd "$(dirname "$0")/.."
PIDFILE=out/devserver.pid
LOG=out/devserver.log
ADDR_PORT="${ADOPTION_KIT_PORT:-8000}"
mkdir -p out

case "${1:-}" in
  start)
    if [ -f "$PIDFILE" ] && kill -0 "$(cat "$PIDFILE")" 2>/dev/null; then
      echo "이미 실행 중 (pid $(cat "$PIDFILE"))"; exit 0
    fi
    nohup .venv/bin/python -m kit serve --host 127.0.0.1 --port "$ADDR_PORT" >"$LOG" 2>&1 &
    echo $! >"$PIDFILE"
    i=0
    while [ $i -lt 40 ]; do
      if curl -fsS "http://127.0.0.1:$ADDR_PORT/healthz" >/dev/null 2>&1; then
        echo "시작됨 (pid $(cat "$PIDFILE"), http://127.0.0.1:$ADDR_PORT/)"; exit 0
      fi
      i=$((i + 1)); sleep 0.25
    done
    echo "시작 실패. $LOG 확인"; cat "$LOG"; exit 1
    ;;
  stop)
    if [ -f "$PIDFILE" ]; then
      kill "$(cat "$PIDFILE")" 2>/dev/null || true
      rm -f "$PIDFILE"
      echo "중지됨"
    else
      echo "실행 중이 아님"
    fi
    ;;
  status)
    if [ -f "$PIDFILE" ] && kill -0 "$(cat "$PIDFILE")" 2>/dev/null; then echo "실행 중 (pid $(cat "$PIDFILE"))"; else echo "실행 중이 아님"; fi
    ;;
  *)
    echo "사용법: sh scripts/devserver.sh start|stop|status"; exit 2
    ;;
esac
