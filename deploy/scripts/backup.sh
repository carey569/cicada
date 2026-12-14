#!/usr/bin/env bash
# deploy/scripts/backup.sh —— 每日备份。由 cicada-backup.timer 调用，也可以手动执行：
#   cd /opt/cicada/deploy && ./scripts/backup.sh
# 内容：
#   cicada-<时间>.tar.gz[.age]：数据库（pg_dump -Fc）、models.yaml、（开启加密时）.env，保留 BACKUP_RETENTION_DAYS 天
#   files-<时间>.tar[.age]：上一次备份之后新增的上传文件（增量）。文件按 sha256 命名、写入后不变，
#     已经打过包的记在 files-manifest.txt 里；增量包要长期保留，恢复时按时间顺序全部解开
# 可选：BACKUP_COPY_DIR 再复制一份（如 Windows 的 D 盘），包保留 BACKUP_COPY_RETENTION_DAYS 天，增量包不删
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

# 2. 文件的增量包（在数据库之后：导出后新上传的文件只是多出的孤儿文件，不会出现「记录在、文件丢了」）
# 用后端镜像以容器内的 UID 10001 列出、打包，文件权限是 600 时也读得到；不依赖 api 在运行
MANIFEST="$DEST/files-manifest.txt"
touch "$MANIFEST"
docker compose run --rm --no-deps -T --entrypoint find migrate /data/files -type f -printf 'files/%P\n' \
  | LC_ALL=C sort > "$WORK/all-files.txt"
LC_ALL=C sort -u "$MANIFEST" -o "$MANIFEST"
LC_ALL=C comm -13 "$MANIFEST" "$WORK/all-files.txt" > "$WORK/new-files.txt"
FILES_OUT=""
if [[ -s "$WORK/new-files.txt" ]]; then
  if [[ -n "${BACKUP_AGE_RECIPIENT:-}" ]]; then
    FILES_OUT="$DEST/files-${STAMP}.tar.age"
  else
    FILES_OUT="$DEST/files-${STAMP}.tar"
  fi
  # 照片压不小，不再 gzip；直接写到备份目录（先写 .partial，完整后改名），不占两倍空间
  docker compose run --rm --no-deps -T --entrypoint tar migrate -C /data -cf - -T - \
    < "$WORK/new-files.txt" \
    | if [[ -n "${BACKUP_AGE_RECIPIENT:-}" ]]; then age -r "$BACKUP_AGE_RECIPIENT"; else cat; fi \
    > "${FILES_OUT}.partial"
  chmod 600 "${FILES_OUT}.partial"
  mv "${FILES_OUT}.partial" "$FILES_OUT"
  cat "$WORK/new-files.txt" >> "$MANIFEST"
  echo "文件增量：$(wc -l < "$WORK/new-files.txt") 个 → $FILES_OUT"
else
  echo "文件增量：没有新文件"
fi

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

# 5. 本地只保留最近 N 天的包（files-* 增量包不删）
find "$DEST" -maxdepth 1 -name 'cicada-*.tar.gz*' -mtime +"${BACKUP_RETENTION_DAYS:-14}" -delete

# 6. 异地（可选）：只同步加密后的文件
if [[ -n "${BACKUP_RCLONE_REMOTE:-}" ]]; then
  if [[ -z "${BACKUP_AGE_RECIPIENT:-}" ]]; then
    echo "未设置 BACKUP_AGE_RECIPIENT，未加密的备份不同步到异地" >&2
  else
    rclone copy "$OUT" "$BACKUP_RCLONE_REMOTE"
    if [[ -n "$FILES_OUT" ]]; then
      rclone copy "$FILES_OUT" "$BACKUP_RCLONE_REMOTE"
    fi
    rclone delete "$BACKUP_RCLONE_REMOTE" --min-age "${BACKUP_REMOTE_RETENTION_DAYS:-30}d" --include 'cicada-*'
  fi
fi

# 6b. 再复制一份（可选）：只复制对方还没有的，包按天数清理，增量包保留
if [[ -n "${BACKUP_COPY_DIR:-}" ]]; then
  mkdir -p "$BACKUP_COPY_DIR"
  find "$DEST" -maxdepth 1 \( -name 'cicada-*.tar.gz*' -o -name 'files-*.tar' -o -name 'files-*.tar.age' \) \
    -exec cp -u {} "$BACKUP_COPY_DIR/" \;
  find "$BACKUP_COPY_DIR" -maxdepth 1 -name 'cicada-*.tar.gz*' \
    -mtime +"${BACKUP_COPY_RETENTION_DAYS:-30}" -delete
fi

# 7. 记录结果（「我」页面显示最近一次备份），顺带检查磁盘
SIZE=$(stat -c %s "$OUT")
docker compose exec -T api cicada backup-status record --file "$(basename "$OUT")" --bytes "$SIZE" \
  || echo "写入备份状态失败（api 未运行？），备份文件本身已生成" >&2
./scripts/check-disk.sh || true
echo "备份完成：$OUT（${SIZE} 字节）"
