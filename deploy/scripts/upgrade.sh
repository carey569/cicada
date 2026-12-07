#!/usr/bin/env bash
# deploy/scripts/upgrade.sh —— 备份 → 拉代码 → 构建 → 迁移 → 重启
#   cd /opt/cicada/deploy && ./scripts/upgrade.sh
# 镜像以 git 短提交号作标签，旧镜像留在本机，回滚时直接切回旧标签（rollback.sh）。
set -euo pipefail
cd "$(dirname "$0")/.."                           # 进入 deploy/

./scripts/backup.sh

PREV=$(grep -m1 '^CICADA_VERSION=' .env | cut -d= -f2 || true)
git -C .. pull --ff-only
NEXT=$(git -C .. rev-parse --short HEAD)
if [[ "$PREV" == "$NEXT" ]]; then
  echo "代码没有更新（${NEXT}），照常重新构建以获得基础镜像的安全更新"
fi
if grep -q '^CICADA_VERSION=' .env; then
  sed -i "s/^CICADA_VERSION=.*/CICADA_VERSION=${NEXT}/" .env
else
  echo "CICADA_VERSION=${NEXT}" >> .env
fi
echo "$(date -Iseconds) ${PREV:-无} -> ${NEXT}" >> .release-history

docker compose build --pull
# migrate 先跑，api / worker / caddy 随后用新镜像重建
docker compose up -d
docker compose ps
echo "已升级到 ${NEXT}。回滚：./scripts/rollback.sh ${PREV:-<旧标签>}"
echo "旧镜像保留最近 5 个版本即可：docker image ls cicada-backend；docker image rm cicada-backend:<标签> cicada-web:<标签>"
