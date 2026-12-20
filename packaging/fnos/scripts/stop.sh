#!/bin/sh
# 音乐下载器 - 停止监督者（其会一并停止 uvicorn 子进程）并清理 socket
set -e

# 校验 PID 确实属于本应用，避免 PID 复用后误杀其它进程
process_is_app() {
  pid="$1"
  [ -n "$pid" ] || return 1
  if [ -r "/proc/$pid/cmdline" ]; then
    tr '\0' ' ' < "/proc/$pid/cmdline" 2>/dev/null | grep -Fq 'app.run'
  elif command -v ps >/dev/null 2>&1; then
    cmdline=$(ps -p "$pid" -o command= 2>/dev/null) || return 0
    printf '%s' "$cmdline" | grep -Fq 'app.run'
  else
    return 0
  fi
}

TRIM_PKGVAR="${TRIM_PKGVAR:-${TRIM_PKVAR:-}}"
if [ -z "$TRIM_PKGVAR" ]; then
  echo "[music-downloader] TRIM_PKGVAR is empty" >&2
  if [ -n "$TRIM_APPDEST" ]; then
    rm -f "$TRIM_APPDEST/app.sock"
  fi
  exit 0
fi

PIDFILE="$TRIM_PKGVAR/run/app.pid"
SERVEPIDFILE="$TRIM_PKGVAR/run/serve.pid"
SOCKET="${TRIM_APPDEST:+$TRIM_APPDEST/app.sock}"
pid=""

if [ -f "$PIDFILE" ]; then
  pid=$(cat "$PIDFILE" 2>/dev/null || true)
fi

if [ -n "$pid" ] && kill -0 "$pid" 2>/dev/null && process_is_app "$pid"; then
  kill "$pid" 2>/dev/null || true
  i=0
  while [ "$i" -lt 15 ]; do
    kill -0 "$pid" 2>/dev/null || break
    i=$((i + 1))
    sleep 1
  done
  if kill -0 "$pid" 2>/dev/null; then
    echo "[music-downloader] graceful stop timeout, killing pid=$pid"
    kill -9 "$pid" 2>/dev/null || true
  fi
fi

# 监督者若被强制结束，可能留下 uvicorn 子进程，一并清理
if [ -f "$SERVEPIDFILE" ]; then
  servepid=$(cat "$SERVEPIDFILE" 2>/dev/null || true)
  if [ -n "$servepid" ] && kill -0 "$servepid" 2>/dev/null && process_is_app "$servepid"; then
    kill "$servepid" 2>/dev/null || true
    i=0
    while [ "$i" -lt 8 ]; do
      kill -0 "$servepid" 2>/dev/null || break
      i=$((i + 1))
      sleep 1
    done
    kill -9 "$servepid" 2>/dev/null || true
  fi
fi

# 兼容 0.1.0 旧版本：旧脚本曾把 pidfile 写到 /run/app.pid
LEGACY_PIDFILE="/run/app.pid"
if [ -f "$LEGACY_PIDFILE" ]; then
  lpid=$(cat "$LEGACY_PIDFILE" 2>/dev/null || true)
  if [ -n "$lpid" ] && kill -0 "$lpid" 2>/dev/null && process_is_app "$lpid"; then
    echo "[music-downloader] stopping legacy pid=$lpid"
    kill "$lpid" 2>/dev/null || true
    i=0
    while [ "$i" -lt 10 ]; do
      kill -0 "$lpid" 2>/dev/null || break
      i=$((i + 1))
      sleep 1
    done
    kill -9 "$lpid" 2>/dev/null || true
    rm -f "$LEGACY_PIDFILE"
  fi
fi

rm -f "$PIDFILE" "$SERVEPIDFILE" "$SOCKET"
echo "[music-downloader] stopped"
