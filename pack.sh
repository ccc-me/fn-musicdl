#!/usr/bin/env bash
# 音乐下载器 - 飞牛 fnOS .fpk 打包脚本
#
#   ./pack.sh           构建 .fpk（默认）
#   ./pack.sh dist      只组装 fpk 工程目录到 dist/fpk/
#   ./pack.sh clean     清理 dist/ 与下载的 fnpack
#
# 依赖：官方 fnpack（脚本会在缺失时自动下载 1.2.3 版本）
# 参考：https://developer.fnnas.com/docs/cli/fnpack/

set -euo pipefail
cd "$(dirname "$0")"

APP_NAME="music-downloader"
FN_PACK_VERSION="1.2.3"
DIST_DIR="dist"
STAGE="$DIST_DIR/fpk/$APP_NAME"
TOOLS_DIR=".tools"

need_cmd() {
  command -v "$1" >/dev/null 2>&1 || {
    echo "缺少命令：$1" >&2
    exit 1
  }
}

download_fnpack() {
  need_cmd curl
  mkdir -p "$TOOLS_DIR"

  local os arch platform
  os="$(uname -s)"
  arch="$(uname -m)"
  case "$os:$arch" in
    Linux:x86_64)          platform="linux-amd64" ;;
    Linux:aarch64|Linux:arm64) platform="linux-arm64" ;;
    Darwin:x86_64)         platform="darwin-amd64" ;;
    Darwin:arm64)          platform="darwin-arm64" ;;
    *)
      echo "不支持的构建平台：$os/$arch，请手动安装 fnpack 并设置 FNPACK=/path/to/fnpack" >&2
      exit 1
      ;;
  esac

  local bin="$PWD/$TOOLS_DIR/fnpack-$FN_PACK_VERSION-$platform"
  if [ ! -x "$bin" ]; then
    echo ">> 下载 fnpack $FN_PACK_VERSION ($platform)"
    curl -fL --retry 3 --max-time 120 \
      -o "$bin" \
      "https://static2.fnnas.com/fnpack/fnpack-$FN_PACK_VERSION-$platform"
    chmod +x "$bin"
  fi
  FNPACK="$bin"
}

resolve_fnpack() {
  if [ -n "${FNPACK:-}" ] && [ -x "$FNPACK" ]; then
    case "$FNPACK" in
      /*) ;;
      *) FNPACK="$PWD/$FNPACK" ;;
    esac
    return
  fi
  if command -v fnpack >/dev/null 2>&1; then
    FNPACK="$(command -v fnpack)"
    return
  fi
  download_fnpack
}

assemble_stage() {
  echo ">> 组装 fpk 工程目录：$STAGE"
  rm -rf "$STAGE"
  mkdir -p "$STAGE/app"

  cp packaging/fnos/manifest "$STAGE/"
  cp -R packaging/fnos/config "$STAGE/"
  cp -R packaging/fnos/cmd "$STAGE/"
  mkdir -p "$STAGE/wizard"
  cp packaging/fnos/ICON.PNG packaging/fnos/ICON_256.PNG "$STAGE/"

  cp -R packaging/fnos/app/ui "$STAGE/app/ui"
  cp -R app "$STAGE/app/app"
  cp -R web "$STAGE/app/web"
  cp requirements.txt "$STAGE/app/"
  cp -R packaging/fnos/scripts "$STAGE/app/scripts"

  find "$STAGE" -name '__pycache__' -type d -prune -exec rm -rf {} + 2>/dev/null || true
  find "$STAGE" -name '*.pyc' -delete 2>/dev/null || true

  chmod +x "$STAGE"/cmd/* "$STAGE"/app/scripts/*.sh

  for path in manifest config/privilege config/resource ICON.PNG ICON_256.PNG \
              cmd/main app/ui/config app/app/run.py app/web/index.html \
              app/requirements.txt app/scripts/start.sh; do
    [ -e "$STAGE/$path" ] || {
      echo "打包失败：缺少 $STAGE/$path" >&2
      exit 1
    }
  done
}

build_fpk() {
  resolve_fnpack
  assemble_stage

  local version output
  version="$(grep '^version[[:space:]]*=' "$STAGE/manifest" | head -n1 | cut -d= -f2 | tr -d '[:space:]')"
  [ -n "$version" ] || {
    echo "打包失败：manifest 中没有 version" >&2
    exit 1
  }

  echo ">> 使用 fnpack 构建 .fpk（$("$FNPACK" --version 2>/dev/null | head -n1 || echo "$FN_PACK_VERSION")）"
  mkdir -p "$DIST_DIR"
  local stage_abs
  stage_abs="$(cd "$STAGE" && pwd)"
  ( cd "$DIST_DIR" && "$FNPACK" build --directory "$stage_abs" )

  output="$DIST_DIR/$APP_NAME.fpk"
  [ -f "$output" ] || {
    echo "打包失败：未生成 $output" >&2
    exit 1
  }
  mv -f "$output" "$DIST_DIR/$APP_NAME-$version.fpk"
  echo ">> 完成：$DIST_DIR/$APP_NAME-$version.fpk"
}

clean_all() {
  rm -rf "$DIST_DIR" "$TOOLS_DIR"
  echo ">> 已清理 $DIST_DIR 和 $TOOLS_DIR"
}

case "${1:-fpk}" in
  fpk|all) build_fpk ;;
  dist)    assemble_stage; echo ">> 工程目录：$STAGE" ;;
  clean)   clean_all ;;
  *) echo "用法：$0 [fpk|dist|clean]" >&2; exit 1 ;;
esac
