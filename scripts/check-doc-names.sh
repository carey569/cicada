#!/bin/sh
# 检查 docs/ 下文档的命名与存放是否符合规范（规范见 docs/README.md）。
# 用法：sh scripts/check-doc-names.sh [文档目录，默认 docs]
# 全部通过时退出码为 0；有问题时逐条列出并以 1 退出。

set -eu

DOCS_DIR="${1:-docs}"
DOCS_DIR="${DOCS_DIR%/}"

if [ ! -d "$DOCS_DIR" ]; then
  echo "未找到目录：$DOCS_DIR" >&2
  exit 1
fi

# YYYY-MM-DD-主题.扩展名：月 01-12，日 01-31，主题不含空白字符
NAME_RE='^[0-9]{4}-(0[1-9]|1[0-2])-(0[1-9]|[12][0-9]|3[01])-[^[:space:]]+\.[A-Za-z0-9]+$'

report=$(mktemp)
trap 'rm -f "$report"' EXIT

find "$DOCS_DIR" -type f \
  ! -name 'README.md' ! -name '.gitkeep' ! -name '.DS_Store' \
  ! -path "$DOCS_DIR/assets/*" |
while IFS= read -r f; do
  rel="${f#"$DOCS_DIR"/}"
  case "$rel" in
    (*/*) ;;
    (*)
      echo "位置不对（不要直接放在 $DOCS_DIR/ 根目录，请移入类型子目录）：$f"
      continue
      ;;
  esac
  name=$(basename "$f")
  if ! printf '%s\n' "$name" | grep -Eq "$NAME_RE"; then
    echo "命名不符（应为 YYYY-MM-DD-主题.md）：$f"
  fi
done > "$report"

if [ -s "$report" ]; then
  cat "$report"
  count=$(wc -l < "$report" | tr -d ' ')
  echo "共 $count 处问题，规范见 $DOCS_DIR/README.md" >&2
  exit 1
fi

echo "文档命名与存放检查通过：$DOCS_DIR"
