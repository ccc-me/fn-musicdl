#!/bin/sh
# 音乐下载器 - 启动：app.run 监督者 + uvicorn 子进程绑定 Unix Socket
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

# 兼容旧脚本写法；官方变量名为 TRIM_PKGVAR
TRIM_PKGVAR="${TRIM_PKGVAR:-${TRIM_PKVAR:-}}"
if [ -z "$TRIM_PKGVAR" ]; then
  echo "[music-downloader] TRIM_PKGVAR is empty" >&2
  exit 1
fi
if [ -z "$TRIM_APPDEST" ]; then
  echo "[music-downloader] TRIM_APPDEST is empty" >&2
  exit 1
fi

umask 0
mkdir -p "$TRIM_PKGVAR/logs" "$TRIM_PKGVAR/run" "$TRIM_PKGVAR/home"
export HOME="$TRIM_PKGVAR/home"
cd "$TRIM_APPDEST"

VENV_DIR="${MUSICDL_VENV:-$TRIM_PKGVAR/venv}"
VENV_PY="$VENV_DIR/bin/python"
PIDFILE="$TRIM_PKGVAR/run/app.pid"
SOCKET="$TRIM_APPDEST/app.sock"

if [ ! -x "$VENV_PY" ]; then
  echo "[music-downloader] Python venv missing: $VENV_PY (run install first)" >&2
  exit 1
fi

export PYTHONDONTWRITEBYTECODE=1

# 先看 socket 是否真的可用（即使 pidfile 丢失，也不要重复启动）
if "$VENV_PY" -m app.run --check >/dev/null 2>&1; then
  echo "[music-downloader] already running (socket healthy)"
  exit 0
fi

# 已有实例：健康则直接返回；不健康则先停掉再拉起（防止旧进程占着 PID 却不可用）
if [ -f "$PIDFILE" ]; then
  oldpid=$(cat "$PIDFILE" 2>/dev/null || true)
  if [ -n "$oldpid" ] && kill -0 "$oldpid" 2>/dev/null; then
    i=0
    while [ "$i" -lt 10 ]; do
      if "$VENV_PY" -m app.run --check >/dev/null 2>&1; then
        echo "[music-downloader] already running pid=$oldpid socket=$SOCKET"
        exit 0
      fi
      i=$((i + 1))
      sleep 1
    done
    if process_is_app "$oldpid"; then
      echo "[music-downloader] existing process pid=$oldpid is unhealthy, restarting"
      sh "$(dirname "$0")/stop.sh" >/dev/null 2>&1 || true
    else
      echo "[music-downloader] pid=$oldpid is not this app, removing stale pidfile"
    fi
  fi
  rm -f "$PIDFILE"
fi

# 不再盲目删除 socket：app.run 会先探活，确认是残留文件才清理

# 直接以当前生命周期用户运行：run-as=root 时需要写任意下载目录；
# run-as=package 时则自然降权为包用户。
nohup "$VENV_PY" -m app.run \
  >> "$TRIM_PKGVAR/logs/app.log" 2>&1 &
echo $! > "$PIDFILE"

pid=$(cat "$PIDFILE" 2>/dev/null || true)

# 等待 socket 真正可连接，避免 fnOS 认为启动成功后网关却连不上
i=0
while [ "$i" -lt 30 ]; do
  if "$VENV_PY" -m app.run --check >/dev/null 2>&1; then
    echo "[music-downloader] started pid=$pid socket=$SOCKET"
    exit 0
  fi
  if [ -n "$pid" ] && ! kill -0 "$pid" 2>/dev/null; then
    echo "[music-downloader] start failed: supervisor exited" >&2
    tail -n 50 "$TRIM_PKGVAR/logs/app.log" >&2 2>/dev/null || true
    exit 1
  fi
  i=$((i + 1))
  sleep 1
done

echo "[music-downloader] start timeout waiting for socket: $SOCKET" >&2
tail -n 50 "$TRIM_PKGVAR/logs/app.log" >&2 2>/dev/null || true
exit 1
