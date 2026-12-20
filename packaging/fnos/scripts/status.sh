#!/bin/sh
# 音乐下载器 - 状态：socket 真的可连接才算运行中（只检查文件存在会误报）
# 运行返回 0，未运行返回 3。

TRIM_PKGVAR="${TRIM_PKGVAR:-${TRIM_PKVAR:-}}"
if [ -z "$TRIM_PKGVAR" ] || [ -z "$TRIM_APPDEST" ]; then
  exit 3
fi

SOCKET="$TRIM_APPDEST/app.sock"
PIDFILE="$TRIM_PKGVAR/run/app.pid"
VENV_DIR="${MUSICDL_VENV:-$TRIM_PKGVAR/venv}"
VENV_PY="$VENV_DIR/bin/python"

if [ ! -S "$SOCKET" ]; then
  exit 3
fi

# 优先走真实健康检查
if [ -x "$VENV_PY" ]; then
  cd "$TRIM_APPDEST" 2>/dev/null || exit 3
  if "$VENV_PY" -m app.run --check >/dev/null 2>&1; then
    echo "[music-downloader] running"
    exit 0
  fi
  exit 3
fi

# 兜底：venv 不可用时，socket 存在且监督者进程存活即视为运行中
if [ -f "$PIDFILE" ]; then
  pid=$(cat "$PIDFILE" 2>/dev/null || true)
  if [ -n "$pid" ] && kill -0 "$pid" 2>/dev/null; then
    echo "[music-downloader] running"
    exit 0
  fi
fi
exit 3
