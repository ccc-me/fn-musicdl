#!/usr/bin/env bash
# 音乐下载器 - 飞牛 fnOS .fpk 打包脚本
#
#   ./pack.sh 0.1.15      构建 .fpk（版本号由参数注入产物，不改工作树）
#   ./pack.sh             构建 .fpk（版本号取 app/version.py）
#   ./pack.sh dist 0.1.15 只组装 fpk 工程目录到 dist/fpk/
#   ./pack.sh clean       清理 dist/ 与下载的 fnpack/uv
#
# 依赖：官方 fnpack、uv（脚本会在缺失时自动下载并校验 sha256）
# 参考：https://developer.fnnas.com/docs/cli/fnpack/

set -euo pipefail
cd "$(dirname "$0")"

APP_NAME="music-downloader"
FN_PACK_VERSION="1.2.3"
UV_VERSION="0.13.13"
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

sha256_of() {
  if command -v sha256sum >/dev/null 2>&1; then
    sha256sum "$1" | awk '{print $1}'
  elif command -v shasum >/dev/null 2>&1; then
    shasum -a 256 "$1" | awk '{print $1}'
  else
    echo "缺少 sha256sum/shasum，无法校验下载文件" >&2
    exit 1
  fi
}

resolve_version() {
  local version="${1:-${VERSION:-}}"
  if [ -z "$version" ]; then
    version="$(sed -n "s/^VERSION *= *['\"]\\([^'\"]*\\)['\"].*/\\1/p" app/version.py | head -n1)"
  fi
  if [ -z "$version" ]; then
    echo "打包失败：未指定版本号，且 app/version.py 中没有 VERSION" >&2
    exit 1
  fi
  if ! printf '%s' "$version" | grep -Eq '^[0-9]+\.[0-9]+\.[0-9]+([.-][0-9A-Za-z]+)*$'; then
    echo "打包失败：版本号格式无效：$version（示例：0.1.15）" >&2
    exit 1
  fi
  APP_VERSION="$version"
}

resolve_uv() {
  # 显式指定的 uv（测试/离线构建）优先
  if [ -n "${UV_BIN:-}" ] && [ -x "$UV_BIN" ]; then
    return
  fi
  # 其次使用工作树里已有的 uv（本地开发时已手动放置），否则按平台下载并校验 sha256
  if [ -x packaging/fnos/scripts/uv ]; then
    UV_BIN="$PWD/packaging/fnos/scripts/uv"
    return
  fi
  need_cmd curl
  need_cmd tar
  mkdir -p "$TOOLS_DIR"

  local os arch target tarball expected
  os="$(uname -s)"
  arch="$(uname -m)"
  case "$os:$arch" in
    Linux:x86_64)          target="x86_64-unknown-linux-gnu"; expected="f5721ccf97321af0b405ca7d615a830a332848e3dfb293bcd93e95c829ab37a9" ;;
    Linux:aarch64|Linux:arm64) target="aarch64-unknown-linux-gnu"; expected="0fde2c32458c8679c6abfd391a99a3c313527d777859ac2331aa9882bff0aa9e" ;;
    Darwin:x86_64)         target="x86_64-apple-darwin"; expected="3d03adbdd9f943190a6cc21042396d084f5389a2f2fdeea947616ed8f39d90f5" ;;
    Darwin:arm64)          target="aarch64-apple-darwin"; expected="9e859ab62a9ad9a37ad8f33bb6982fd1529f1d6cd166355b77eb30fec703a5e5" ;;
    *)
      echo "不支持的 uv 平台：$os/$arch；请手动放置 packaging/fnos/scripts/uv" >&2
      exit 1
      ;;
  esac
  tarball="$TOOLS_DIR/uv-$UV_VERSION-$target.tar.gz"
  if [ ! -f "$tarball" ]; then
    echo ">> 下载 uv $UV_VERSION ($target)"
    curl -fL --retry 3 --max-time 180 -o "$tarball" \
      "https://github.com/astral-sh/uv/releases/download/$UV_VERSION/uv-$target.tar.gz"
  fi
  local actual
  actual="$(sha256_of "$tarball")"
  if [ "$actual" != "$expected" ]; then
    echo "打包失败：uv 压缩包 sha256 校验失败：$tarball" >&2
    echo "  期望：$expected" >&2
    echo "  实际：$actual" >&2
    exit 1
  fi
  local extract_dir="$TOOLS_DIR/uv-$UV_VERSION-$target"
  rm -rf "$extract_dir"
  mkdir -p "$extract_dir"
  tar -xzf "$tarball" -C "$extract_dir"
  UV_BIN="$(find "$extract_dir" -type f -name uv | head -n1)"
  if [ -z "$UV_BIN" ] || [ ! -f "$UV_BIN" ]; then
    echo "打包失败：uv 压缩包中未找到 uv 可执行文件" >&2
    exit 1
  fi
  chmod +x "$UV_BIN"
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

  resolve_uv
  cp -f "$UV_BIN" "$STAGE/app/scripts/uv"
  chmod +x "$STAGE/app/scripts/uv"

  find "$STAGE" -name '__pycache__' -type d -prune -exec rm -rf {} + 2>/dev/null || true
  find "$STAGE" -name '*.pyc' -delete 2>/dev/null || true

  chmod +x "$STAGE"/cmd/* "$STAGE"/app/scripts/*.sh

  inject_version

  for path in manifest config/privilege config/resource ICON.PNG ICON_256.PNG \
              cmd/main app/ui/config app/app/run.py app/web/index.html \
              app/requirements.txt app/scripts/start.sh app/scripts/uv \
              app/app/version.py app/web/app.js; do
    [ -e "$STAGE/$path" ] || {
      echo "打包失败：缺少 $STAGE/$path" >&2
      exit 1
    }
  done
}

inject_version() {
  echo ">> 注入版本号：$APP_VERSION（仅写入 $STAGE，不改动源码工作树）"
  local v="$APP_VERSION"
  sed -i.bak -E "s/^version[[:space:]]*=.*/version                 = $v/" "$STAGE/manifest"
  sed -i.bak -E "s/^VERSION = '.*'/VERSION = '$v'/" "$STAGE/app/app/version.py"
  sed -i.bak -E "s/^(const|let) CLIENT_VERSION = '.*';/\1 CLIENT_VERSION = '$v';/" \
    "$STAGE/app/web/app.js"
  sed -i.bak -E "s/\\?v=[^\"']+/\\?v=$v/g" "$STAGE/app/web/index.html"
  sed -i.bak -E "s/\\?v=[^\"']+/\\?v=$v/g" "$STAGE/app/ui/config"
  rm -f "$STAGE"/*.bak "$STAGE"/app/app/*.bak "$STAGE"/app/web/*.bak \
    "$STAGE"/app/ui/*.bak

  # 校验：版本号已写入所有产物位置，且没有残留占位符
  local manifest_v py_v js_v html_v cfg_v
  manifest_v="$(sed -n 's/^version[[:space:]]*=[[:space:]]*//p' "$STAGE/manifest" | head -n1 | tr -d '[:space:]')"
  py_v="$(sed -n "s/^VERSION = '\\(.*\\)'/\\1/p" "$STAGE/app/app/version.py")"
  js_v="$(sed -n "s/^let CLIENT_VERSION = '\\(.*\\)';/\\1/p" "$STAGE/app/web/app.js")"
  html_v="$(grep -o '?v=[^"'"'"']*' "$STAGE/app/web/index.html" | sort -u)"
  cfg_v="$(grep -o '?v=[^"'"'"']*' "$STAGE/app/ui/config" | sort -u)"
  if [ "$manifest_v" != "$v" ] || [ "$py_v" != "$v" ] || [ "$js_v" != "$v" ] \
     || [ "$html_v" != "?v=$v" ] || [ "$cfg_v" != "?v=$v" ]; then
    echo "打包失败：版本号注入不一致" >&2
    echo "  manifest=$manifest_v version.py=$py_v app.js=$js_v index.html=$html_v ui/config=$cfg_v" >&2
    exit 1
  fi
  if grep -RIn --exclude='*.map' -e '^version[[:space:]]*=.*0\.0\.0' \
      -e "CLIENT_VERSION = 'dev'" -e '?v=dev' "$STAGE/manifest" \
      "$STAGE/app/app/version.py" \
      "$STAGE/app/web/app.js" "$STAGE/app/web/index.html" \
      "$STAGE/app/ui/config" >/dev/null 2>&1; then
    echo "打包失败：产物中仍有版本占位符" >&2
    exit 1
  fi
}

build_fpk() {
  resolve_fnpack
  assemble_stage

  local version output
  version="$APP_VERSION"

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
  fpk|all) resolve_version "${2:-}"; build_fpk ;;
  dist)    resolve_version "${2:-}"; assemble_stage; echo ">> 工程目录：$STAGE" ;;
  clean)   clean_all ;;
  [0-9]*)  resolve_version "$1"; build_fpk ;;
  *) echo "用法：$0 [fpk|dist|clean] [版本号]；或 $0 版本号（示例：$0 0.1.15）" >&2; exit 1 ;;
esac
