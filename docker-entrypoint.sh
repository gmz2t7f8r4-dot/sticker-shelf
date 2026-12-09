#!/bin/sh
# 持久卷挂上来时目录属主通常是 root：先修好 /data 的权限，再降权跑服务。
set -e

DATA_DIR="${STICKER_DATA_DIR:-/data}"

if [ "$(id -u)" = "0" ]; then
  mkdir -p "$DATA_DIR"
  chown -R shelf:shelf "$DATA_DIR" 2>/dev/null || true
  exec setpriv --reuid=shelf --regid=shelf --init-groups "$@"
fi

exec "$@"
