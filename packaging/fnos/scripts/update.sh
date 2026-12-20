#!/bin/sh
# 音乐下载器 - 升级：重装依赖 + 重启
set -e
sh "$(dirname "$0")/install.sh"
sh "$(dirname "$0")/stop.sh" 2>/dev/null || true
sh "$(dirname "$0")/start.sh"
echo "[music-downloader] updated"
