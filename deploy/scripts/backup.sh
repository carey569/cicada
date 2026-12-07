#!/usr/bin/env bash
# deploy/scripts/backup.sh —— 每日备份。由 cicada-backup.timer 调用，也可以手动执行：
#   cd /opt/cicada/deploy && ./scripts/backup.sh
# 内容：数据库（pg_dump -Fc）→ 上传的文件 → models.yaml →（开启加密时）.env，打成一个包。
# 依赖：开启加密时宿主机要装 age，开启异地备份时要装 rclone。
set -euo pipefail
cd "$(dirname "$0")/.."                           # 进入 deploy/
[[ -f ./.env ]] || { echo "缺少 deploy/.env：先 cp .env.example .env 并填写" >&2; exit 1; }
set -a
# shellcheck source=/dev/null
source ./.env
set +a
: "${POSTGRES_USER:?.env 里缺 POSTGRES_USER}" "${POSTGRES_DB:?.env 里缺 POSTGRES_DB}"

DATA_ROOT="${CICADA_DATA_ROOT:-/srv/cicada}"
STAMP=$(date -u +%Y%m%dT%H%M%SZ)
DEST="${DATA_ROOT}/backups"
mkdir -p "$DEST"
# 未加密的中间文件只放在这个临时目录（权限 700），结束时删除
WORK=$(mktemp -d "${DEST}/.tmp-${STAMP}-XXXX")
trap 'rm -rf "$WORK"' EXIT

# 1. 数据库
docker compose exec -T db pg_dump -U "$POSTGRES_USER" -d "$POSTGRES_DB" -Fc > "$WORK/db.dump"
# 校验导出文件能被 pg_restore 读出目录
docker compose exec -T db pg_restore --list < "$WORK/db.dump" > /dev/null

# 2. 文件（在数据库之后：导出后新上传的文件只是多出的孤儿文件，不会出现「记录在、文件丢了」）
# 用后端镜像以容器内的 UID 10001 打包，文件权限是 600 时也读得到；不依赖 api 在运行
docker compose run --rm --no-deps -T --entrypoint tar migrate -C /data -cf - files > "$WORK/files.tar"

# 3. 配置
if [[ -f ../backend/config/models.yaml ]]; then
  cp ../backend/config/models.yaml "$WORK/models.yaml"
fi

# 4. 打包；有公钥就加密，并带上 .env
if [[ -n "${BACKUP_AGE_RECIPIENT:-}" ]]; then
  cp ./.env "$WORK/env"
  OUT="$DEST/cicada-${STAMP}.tar.gz.age"
  tar -C "$WORK" -cz . | age -r "$BACKUP_AGE_RECIPIENT" > "$OUT"
else
  OUT="$DEST/cicada-${STAMP}.tar.gz"
  tar -C "$WORK" -czf "$OUT" .
fi
chmod 600 "$OUT"

# 5. 本地只保留最近 N 天
find "$DEST" -maxdepth 1 -name 'cicada-*.tar.gz*' -mtime +"${BACKUP_RETENTION_DAYS:-14}" -delete

# 6. 异地（可选）：只同步加密后的文件
if [[ -n "${BACKUP_RCLONE_REMOTE:-}" ]]; then
  if [[ -z "${BACKUP_AGE_RECIPIENT:-}" ]]; then
    echo "未设置 BACKUP_AGE_RECIPIENT，未加密的备份不同步到异地" >&2
  else
    rclone copy "$OUT" "$BACKUP_RCLONE_REMOTE"
    rclone delete "$BACKUP_RCLONE_REMOTE" --min-age "${BACKUP_REMOTE_RETENTION_DAYS:-30}d" --include 'cicada-*'
  fi
fi

# 7. 记录结果（「我」页面显示最近一次备份），顺带检查磁盘
SIZE=$(stat -c %s "$OUT")
docker compose exec -T api cicada backup-status record --file "$(basename "$OUT")" --bytes "$SIZE" \
  || echo "写入备份状态失败（api 未运行？），备份文件本身已生成" >&2
./scripts/check-disk.sh || true
echo "备份完成：$OUT（${SIZE} 字节）"
