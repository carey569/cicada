#!/usr/bin/env bash
# deploy/scripts/check-disk.sh —— 磁盘使用率超过 DISK_ALERT_PERCENT 时给自己发推送。
# backup.sh 每天结束时调用一次，也可以手动执行。检查数据目录和 Docker 目录（镜像、日志）所在的磁盘。
set -euo pipefail
cd "$(dirname "$0")/.."                           # 进入 deploy/
[[ -f ./.env ]] || { echo "缺少 deploy/.env：先 cp .env.example .env 并填写" >&2; exit 1; }
set -a
# shellcheck source=/dev/null
source ./.env
set +a

DATA_ROOT="${CICADA_DATA_ROOT:-/srv/cicada}"
LIMIT="${DISK_ALERT_PERCENT:-80}"
DOCKER_ROOT=$(docker info --format '{{.DockerRootDir}}' 2>/dev/null || echo /var/lib/docker)

# 同一块盘只报一次
declare -A seen=()
for path in "$DATA_ROOT" "$DOCKER_ROOT"; do
  [[ -e "$path" ]] || continue
  mount=$(df --output=target "$path" | tail -1)
  [[ -n "${seen[$mount]:-}" ]] && continue
  seen[$mount]=1
  used=$(df --output=pcent "$path" | tail -1 | tr -dc '0-9')
  echo "磁盘 ${mount}：已用 ${used}%（阈值 ${LIMIT}%）"
  if (( used >= LIMIT )); then
    docker compose exec -T api cicada notify \
      --title "磁盘使用 ${used}%" \
      --body "${path} 所在磁盘（${mount}）空间不足，阈值 ${LIMIT}%" \
      || echo "推送告警失败（api 未运行？）" >&2
  fi
done
