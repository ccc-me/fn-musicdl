#!/bin/sh
# 音乐下载器 - 卸载（只清理应用自身数据，不动用户下载目录）
# 应用 target 与数据目录由 fnOS 在卸载时回收。
sh "$(dirname "$0")/stop.sh" 2>/dev/null || true
rm -f "$TRIM_APPDEST/app.sock"
exit 0
