#!/bin/sh
# 音乐下载器 - 原生飞牛应用 安装脚本
#
# 依赖安装策略：
#   1) 优先使用随包分发的 uv（并行下载 + 全局缓存），首次安装也能快很多；
#   2) uv 不可用时回退 pip；
#   3) 两者都使用 $TRIM_PKGVAR/pip-cache 作为持久缓存，升级时只补差量。
set -e

TRIM_PKGVAR="${TRIM_PKGVAR:-${TRIM_PKVAR:-}}"
if [ -z "$TRIM_PKGVAR" ]; then
  echo "[music-downloader] TRIM_PKGVAR is empty" >&2
  exit 1
fi
if [ -z "$TRIM_APPDEST" ]; then
  echo "[music-downloader] TRIM_APPDEST is empty" >&2
  exit 1
fi

echo "[music-downloader] install: APPDEST=$TRIM_APPDEST PKGETC=$TRIM_PKGETC PKGVAR=$TRIM_PKGVAR"

# 1) 目录与变量
mkdir -p "$TRIM_PKGVAR/logs" "$TRIM_PKGVAR/run" "$TRIM_PKGVAR/home" "$TRIM_PKGVAR/bin" "$TRIM_PKGETC"
export HOME="$TRIM_PKGVAR/home"
VENV_DIR="${MUSICDL_VENV:-$TRIM_PKGVAR/venv}"
PYTHON_BIN="${PYTHON_BIN:-python3}"
CACHE_DIR="${MUSICDL_PIP_CACHE:-$TRIM_PKGVAR/pip-cache}"
REQ_FILE="$TRIM_APPDEST/requirements.txt"
export PYTHON_BIN

# 2) venv：已存在则复用，升级时不重建
if [ ! -x "$VENV_DIR/bin/python" ]; then
  echo "[music-downloader] creating venv: $VENV_DIR (python: $PYTHON_BIN)"
  "$PYTHON_BIN" -m venv "$VENV_DIR"
fi

# 3) uv：包内 $TRIM_APPDEST/scripts/uv 是随包分发的二进制，
#    复制到可写的 PKGVAR 再执行（target 可能是只读的，也避免依赖包内 exec 位）
UV_SRC="$(dirname "$0")/uv"
UV_BIN="${MUSICDL_UV:-$TRIM_PKGVAR/bin/uv}"
if [ -z "${MUSICDL_UV:-}" ] && [ -f "$UV_SRC" ]; then
  cp -f "$UV_SRC" "$UV_BIN" 2>/dev/null || true
fi
chmod +x "$UV_BIN" 2>/dev/null || true

use_uv=0
if [ -x "$UV_BIN" ] && "$UV_BIN" --version >/dev/null 2>&1; then
  use_uv=1
  echo "[music-downloader] installer: uv ($("$UV_BIN" --version 2>&1))"
elif [ -x "$UV_SRC" ] && "$UV_SRC" --version >/dev/null 2>&1; then
  UV_BIN="$UV_SRC"
  use_uv=1
  echo "[music-downloader] installer: uv in-package ($("$UV_BIN" --version 2>&1))"
else
  echo "[music-downloader] installer: pip (uv unavailable)"
fi

mkdir -p "$CACHE_DIR"

# 4) 安装依赖
install_via_uv() {
  _index="$1"
  echo "[music-downloader] uv pip install via $_index"
  UV_CACHE_DIR="$CACHE_DIR/uv" UV_HTTP_TIMEOUT=60 UV_PYTHON_DOWNLOADS=never \
    "$UV_BIN" pip install --python "$VENV_DIR/bin/python" \
      --no-progress --index-url "$_index" -r "$REQ_FILE"
}

install_via_pip() {
  _index="$1"
  echo "[music-downloader] pip install via $_index"
  "$VENV_DIR/bin/pip" install --disable-pip-version-check --no-input \
    --retries 5 --timeout 60 --prefer-binary --cache-dir "$CACHE_DIR/pip" \
    --index-url "$_index" -r "$REQ_FILE"
}

FIRST_INDEX="${MUSICDL_PIP_INDEX:-${PIP_INDEX_URL:-https://mirrors.aliyun.com/pypi/simple/}}"
ok=0
last_index=""
for index_url in $FIRST_INDEX \
    https://mirrors.aliyun.com/pypi/simple/ \
    https://pypi.tuna.tsinghua.edu.cn/simple \
    https://mirrors.cloud.tencent.com/pypi/simple/ \
    https://pypi.org/simple; do
  if [ "$index_url" = "$last_index" ]; then
    continue
  fi
  last_index="$index_url"
  if [ "$use_uv" = "1" ]; then
    if install_via_uv "$index_url"; then ok=1; fi
  else
    if install_via_pip "$index_url"; then ok=1; fi
  fi
  if [ "$ok" = "1" ]; then
    break
  fi
  echo "[music-downloader] index failed, trying next: $index_url" >&2
done

if [ "$ok" != "1" ]; then
  echo "[music-downloader] all Python package indexes failed" >&2
  exit 1
fi

echo "[music-downloader] install done (uv=$use_uv cache=$CACHE_DIR)"
