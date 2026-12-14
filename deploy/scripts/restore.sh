#!/usr/bin/env bash
# deploy/scripts/restore.sh <备份文件> [--drill]
#   <备份文件> 是 cicada-<时间>.tar.gz[.age]；文件从同一目录下的 files-*.tar[.age] 增量包里恢复
#   （按时间顺序全部解开）。2026-12-14 之前的旧包自带 files.tar，直接用它。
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
[[ -f "$WORK/db.dump" ]] || { echo "备份包不完整：缺 db.dump" >&2; exit 1; }

# 文件：解到 $WORK/filesroot/files 下
mkdir -p "$WORK/filesroot"
if [[ -f "$WORK/files.tar" ]]; then
  tar -xf "$WORK/files.tar" -C "$WORK/filesroot"
else
  shopt -s nullglob
  parts=("$(dirname "$SRC")"/files-*.tar "$(dirname "$SRC")"/files-*.tar.age)
  shopt -u nullglob
  [[ ${#parts[@]} -gt 0 ]] || { echo "在 $(dirname "$SRC") 下没有找到 files-*.tar 增量包" >&2; exit 1; }
  # 文件名里的时间可以直接按字典序排；同一个文件只会出现在一个增量包里，顺序只影响日志
  while IFS= read -r part; do
    if [[ "$part" == *.age ]]; then
      age -d -i "${AGE_IDENTITY:?解密需要设置 AGE_IDENTITY=私钥文件路径}" "$part" | tar -xf - -C "$WORK/filesroot"
    else
      tar -xf "$part" -C "$WORK/filesroot"
    fi
  done < <(printf '%s\n' "${parts[@]}" | LC_ALL=C sort)
  echo "解开了 ${#parts[@]} 个文件增量包"
fi
mkdir -p "$WORK/filesroot/files"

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
  echo "文件数：$(find "$WORK/filesroot/files" -type f | wc -l)"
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

# 文件：先搬到数据目录旁边，再整体替换，失败时旧目录还在
rm -rf "$DATA_DIR/files.restore"
mkdir -p "$DATA_DIR/files.restore"
mv "$WORK/filesroot/files" "$DATA_DIR/files.restore/"   # 同一文件系统时只是改名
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
