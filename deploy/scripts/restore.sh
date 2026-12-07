#!/usr/bin/env bash
# deploy/scripts/restore.sh <备份文件> [--drill]
#   带 --drill：恢复到一个临时数据库容器里核对数据，不影响线上（每月演练一次）
#   不带 --drill：覆盖恢复到当前环境（会停服务）；要改文件属主，用 sudo -E 执行
#   解密 .age 备份需要设置 AGE_IDENTITY=/path/to/cicada-backup.key（私钥平时不放在服务器上）
set -euo pipefail
cd "$(dirname "$0")/.."                           # 进入 deploy/
SRC="$(realpath "${1:?用法：restore.sh <备份文件> [--drill]}")"
MODE="${2:-}"
[[ -f ./.env ]] || { echo "缺少 deploy/.env：先 cp .env.example .env 并填写" >&2; exit 1; }
set -a
# shellcheck source=/dev/null
source ./.env
set +a
: "${POSTGRES_USER:?.env 里缺 POSTGRES_USER}" "${POSTGRES_DB:?.env 里缺 POSTGRES_DB}"

DATA_ROOT="${CICADA_DATA_ROOT:-/srv/cicada}"
DATA_DIR="${DATA_ROOT}/data"
WORK=$(mktemp -d); trap 'rm -rf "$WORK"' EXIT

if [[ "$SRC" == *.age ]]; then
  age -d -i "${AGE_IDENTITY:?解密需要设置 AGE_IDENTITY=私钥文件路径}" "$SRC" | tar -xz -C "$WORK"
else
  tar -xzf "$SRC" -C "$WORK"
fi
[[ -f "$WORK/db.dump" && -f "$WORK/files.tar" ]] || { echo "备份包不完整：缺 db.dump 或 files.tar" >&2; exit 1; }

# ---- 演练：临时容器，不碰线上数据，不映射任何端口 ----
if [[ "$MODE" == "--drill" ]]; then
  NAME="cicada-drill-$$"
  docker run -d --rm --name "$NAME" -e POSTGRES_PASSWORD=drill \
    "${DOCKERHUB_PREFIX:-}pgvector/pgvector:pg16" > /dev/null
  trap 'docker rm -f "$NAME" > /dev/null 2>&1; rm -rf "$WORK"' EXIT
  until docker exec "$NAME" pg_isready -U postgres > /dev/null 2>&1; do sleep 1; done
  # 镜像初始化时会重启一次 postgres，再确认一次
  sleep 3
  until docker exec "$NAME" pg_isready -U postgres > /dev/null 2>&1; do sleep 1; done
  docker exec -i "$NAME" createdb -U postgres cicada
  docker exec -i "$NAME" pg_restore -U postgres -d cicada --no-owner < "$WORK/db.dump"
  docker exec -i "$NAME" psql -U postgres -d cicada -c \
    "select (select count(*) from records) as records,
            (select count(*) from chunks) as chunks,
            (select count(*) from reminders) as reminders,
            (select max(created_at) from records) as latest_record;"
  echo "文件数：$(tar -tf "$WORK/files.tar" | grep -vc '/$' || true)"
  echo "演练完成，临时容器 ${NAME} 已删除。"
  exit 0
fi

# ---- 覆盖恢复 ----
if [[ "$(id -u)" -ne 0 ]]; then
  echo "覆盖恢复要改文件属主，请用 sudo -E $0 $*" >&2
  exit 1
fi
read -r -p "将覆盖当前数据库和文件，输入 yes 继续：" ok
[[ "$ok" == "yes" ]] || { echo "已取消"; exit 1; }

docker compose stop caddy api worker
docker compose up -d db
until docker compose exec -T db pg_isready -U "$POSTGRES_USER" > /dev/null 2>&1; do sleep 1; done
docker compose exec -T db dropdb -U "$POSTGRES_USER" --if-exists --force "$POSTGRES_DB"
docker compose exec -T db createdb -U "$POSTGRES_USER" -O "$POSTGRES_USER" "$POSTGRES_DB"
if ! docker compose exec -T db pg_restore -U "$POSTGRES_USER" -d "$POSTGRES_DB" --no-owner < "$WORK/db.dump"; then
  echo "pg_restore 有报错，检查上面的输出；caddy、api、worker 保持停止" >&2
  exit 1
fi

# 文件：先解到旁边，再整体替换，失败时旧目录还在
mkdir -p "$DATA_DIR/files.restore"
tar -xf "$WORK/files.tar" -C "$DATA_DIR/files.restore"
OLD=""
if [[ -d "$DATA_DIR/files" ]]; then
  OLD="$DATA_DIR/files.old.$(date +%s)"
  mv "$DATA_DIR/files" "$OLD"
fi
mv "$DATA_DIR/files.restore/files" "$DATA_DIR/files"
rmdir "$DATA_DIR/files.restore"
chown -R 10001:10001 "$DATA_DIR"

# models.yaml 和 .env 不自动覆盖：仓库里的版本可能更新，需要时手动对比
for f in models.yaml env; do
  if [[ -f "$WORK/$f" ]]; then
    cp "$WORK/$f" "./restored-${f}"
    chmod 600 "./restored-${f}"
    chown "${SUDO_UID:-0}:${SUDO_GID:-0}" "./restored-${f}"
    echo "备份里的 ${f} 已放到 deploy/restored-${f}，需要时手动对比后替换"
  fi
done

docker compose up -d
echo "恢复完成。确认无误后删除 ${OLD:-旧文件目录}，以及 deploy/restored-*"
