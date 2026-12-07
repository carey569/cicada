#!/usr/bin/env bash
# deploy/scripts/rollback.sh <旧版本标签>
#   cd /opt/cicada/deploy && ./scripts/rollback.sh 3f2a91c
# 只换回旧镜像，不回退数据库，也不改 git 工作区。升级前后的标签记录在 .release-history。
# 升级里如果带了数据库迁移，旧代码认不出新的迁移版本，migrate 会失败、api / worker 不会启动：
# 这时改用 restore.sh 恢复 upgrade.sh 在升级前自动做的那份备份。
set -euo pipefail
cd "$(dirname "$0")/.."                           # 进入 deploy/
TAG="${1:?用法：rollback.sh <旧版本标签>（见 deploy/.release-history）}"

for image in cicada-backend cicada-web; do
  if ! docker image inspect "${image}:${TAG}" > /dev/null 2>&1; then
    echo "本机没有镜像 ${image}:${TAG}，无法回滚。已有的标签：" >&2
    docker image ls "$image" --format '  {{.Tag}}  {{.CreatedSince}}' >&2
    exit 1
  fi
done

CURRENT=$(grep -m1 '^CICADA_VERSION=' .env | cut -d= -f2 || true)
sed -i "s/^CICADA_VERSION=.*/CICADA_VERSION=${TAG}/" .env
echo "$(date -Iseconds) ${CURRENT:-无} -> ${TAG}（回滚）" >> .release-history

if ! docker compose up -d --no-build; then
  echo "启动失败。如果是 migrate 报找不到迁移版本，说明升级带了数据库迁移，" >&2
  echo "请用 restore.sh 恢复升级前的备份（ls -t ${CICADA_DATA_ROOT:-/srv/cicada}/backups | head）。" >&2
  exit 1
fi
docker compose ps
echo "已回滚到 ${TAG}"
