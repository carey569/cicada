#!/usr/bin/env bash
# deploy/scripts/watchdog.sh —— 由 cicada-watchdog.service 常驻运行
# Docker 不会自动重启 unhealthy 的容器。这里阻塞在 docker events 上（不定时轮询），
# 本项目的容器变成 unhealthy 时重启它，并给自己发一条推送。
set -euo pipefail
cd "$(dirname "$0")/.."                           # 进入 deploy/
PROJECT="${COMPOSE_PROJECT_NAME:-cicada}"

docker events \
  --filter 'type=container' \
  --filter 'event=health_status: unhealthy' \
  --filter "label=com.docker.compose.project=${PROJECT}" \
  --format '{{.Actor.Attributes.name}}' |
while read -r name; do
  echo "$(date -Iseconds) ${name} unhealthy，重启"
  # 循环里的命令都从 /dev/null 读输入，不吃掉 docker events 的输出
  if docker restart "$name" < /dev/null > /dev/null; then
    body="${name} 健康检查失败，已自动重启"
  else
    body="${name} 健康检查失败，自动重启也失败了，请登录服务器查看"
  fi
  docker compose exec -T api cicada notify --title "容器已重启" --body "$body" < /dev/null \
    || echo "推送告警失败（api 未运行？）" >&2
done
