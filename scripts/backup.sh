#!/bin/bash
# 每晚备份投资研究库：数据库导出一份，图片和附件增量同步。数据库导出保留 KEEP_DAYS 天（默认 7），最近 3 份不管多旧都留着。
#
#   BACKUP_DIR=/Volumes/备份盘/research scripts/backup.sh
#
# BACKUP_DIR 放另一块盘或云盘同步目录，不要和仓库、Docker 卷在同一块盘上。
# 定时跑见 docs/backup.md（launchd）。结果写进 data/status/backup.json，失败或太久没成功时 docker compose exec app research-status 会报出来。
set -Eeuo pipefail

REPO="${REPO:-$(cd "$(dirname "$0")/.." && pwd)}"
BACKUP_DIR="${BACKUP_DIR:-}"
KEEP_DAYS="${KEEP_DAYS:-7}"
TASK=backup
. "$REPO/scripts/status.sh"
staging=""
trap 'STATUS_FAILED_LINE=$LINENO; STATUS_FAILED_CMD=$BASH_COMMAND' ERR
cleanup() {
  if [ -n "$staging" ]; then
    rm -f "$staging/archive" "$staging/articles" "$staging/has-images"
    rmdir "$staging"
  fi
}
trap 'rc=$?; cleanup; status_finish "$rc"' EXIT

if [ -z "$BACKUP_DIR" ]; then
  echo "先设 BACKUP_DIR：另一块盘或云盘同步目录。" >&2
  status_fail "没设 BACKUP_DIR"
  exit 2
fi

compose() {
  docker compose --project-directory "$REPO" -f "$REPO/docker-compose.yml" "$@"
}

prune_expired() {
  # 停站几天以后全都过期了，最近 3 份也留着：这次要是导不出来，手上还有能恢复的。
  local latest old
  latest="$(ls -1 "$BACKUP_DIR"/db/research-*.dump 2>/dev/null | sort | tail -n 3 || true)"
  find "$BACKUP_DIR/db" -name 'research-*.dump*' -type f -mtime +"$KEEP_DAYS" | while IFS= read -r old; do
    case "$latest" in
      *"${old%.articles}"*) ;;
      *) rm -f "$old" ;;
    esac
  done
}

stamp="$(date +%Y%m%d-%H%M%S)"
run_step "建备份目录" mkdir -p "$BACKUP_DIR/db" "$BACKUP_DIR/images"
# 过期的先删，再看地方够不够。以前删在最后一步：盘一满，看地方那步就停下，过期的永远删不掉。
run_step "清理过期导出" prune_expired
run_step "核对备份盘可用空间" python3 "$REPO/scripts/backup_space.py" "$BACKUP_DIR/db" "${BACKUP_EXPECTED_MIB:-}"
staging="$(mktemp -d "$BACKUP_DIR/db/.research-${stamp}-v2-XXXXXX")"
name="$(basename "$staging")"
final="$BACKUP_DIR/db/${name#.}.dump"

dump_archive() {
  # psql 持有只读事务直至子进程 pg_dump 结束。第一行是同一快照的篇数和图片引用标记，其余字节是原始 custom dump。
  compose exec -T db psql -XqAt -v ON_ERROR_STOP=1 -U research -d research <<'SQL' | {
BEGIN TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY;
\copy (SELECT pg_export_snapshot(), count(*), EXISTS (SELECT 1 FROM article_images) FROM articles) TO PROGRAM 'read -r snap n images && printf "%s %s\n" "$n" "$images" && exec pg_dump -U research -d research --format=custom --compress=6 --snapshot="$snap"'
COMMIT;
SQL
    IFS=" " read -r articles images || return 1
    case "$images" in t | f) ;; *) return 1 ;; esac
    case "$articles" in '' | *[!0-9]*) return 1 ;; esac
    printf '%s\n' "$articles" > "$staging/articles" && printf '%s\n' "$images" > "$staging/has-images" && cat > "$staging/archive"
  }
}

run_step "导出数据库并记下快照篇数" dump_archive
articles="$(cat "$staging/articles")"
run_step "核对导出目录" compose exec -T db pg_restore --list < "$staging/archive" > /dev/null

if [ -d "$REPO/data/images" ]; then
  # 图片按内容哈希存，同名就是同一张。只增不删，误删了也还在备份里。
  # 备份目录和原图在同一块盘上时先克隆新图，不用一张图占两份地方；克隆不了的由 rsync 复制。
  run_step "克隆新图片" python3 "$REPO/scripts/clone_media.py" "$REPO/data/images" "$BACKUP_DIR/images"
  run_step "同步图片" rsync -a "$REPO/data/images/" "$BACKUP_DIR/images/"
elif [ "$(cat "$staging/has-images")" = t ]; then
  echo "导出中有图片引用，但找不到原图目录 $REPO/data/images。" >&2
  status_fail "导出中有图片引用，找不到用于同步的原图目录"
  exit 1
fi
if [ -d "$REPO/data/files" ]; then
  # 跟帖子一起发的文件（PDF、电子书、Word），和图片一样按内容哈希存。
  run_step "克隆新附件" python3 "$REPO/scripts/clone_media.py" "$REPO/data/files" "$BACKUP_DIR/files"
  run_step "同步附件" rsync -a "$REPO/data/files/" "$BACKUP_DIR/files/"
fi

# 恢复只会选中 .dump。图片同步及篇数记录就绪后才公布导出，正在运行或失败的备份不会盖过上一份。
mv "$staging/articles" "${final}.articles"
mv "$staging/archive" "$final"
size="$(du -h "$final" | cut -f1)"
echo "$(date '+%F %T') 备份完成：${final}，${size}，${articles} 篇" | tee -a "$BACKUP_DIR/backup.log"
# 已成功的快照照常公布。余量不够再写 5 份就提醒：正式库在同一块盘上，等到只够一份时库也快写不进去了。
warning=""
if ! warning="$(python3 "$REPO/scripts/backup_space.py" "$BACKUP_DIR/db" "" 5 2>&1)"; then
  echo "备份完成时：${warning}" >&2
fi
status_ok "${size}，${articles} 篇" "$warning"
