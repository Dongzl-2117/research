#!/bin/bash
# 孤独进化体公众号每天抓一次：research-crawl-wechat 向极致了查最新文章（每次约 0.14 元），新文章的正文从公众号原文页取
# （取不到才用极致了的正文，每篇约 0.03 元），写进 data/inbox/gudujinhuati 并入库；再下载外链图片，
# 新文章当场识图、整理判断、写摘要、给段落打分（research-process-new，不等夜间、不避开高峰价）。
# 极致了 key 和方伟公众号共用：仓库根 .env 的 DAJIALA_KEY，docker compose 透传进容器。
# 这个号 2026-08-28 以后没发过文章：库里最新一篇早于 IDLE_AFTER_DAYS 天时，7 天才查一次列表（--idle-after），
# 其余几天这一步不花钱、照常记成功；查到新文章后自己回到每天查。IDLE_AFTER_DAYS=0 关掉，天天查。
#   scripts/crawl-gudujinhuati.sh
set -Eeuo pipefail

REPO="${REPO:-$(cd "$(dirname "$0")/.." && pwd)}"
SOURCE=gudujinhuati
TASK=crawl-gudujinhuati
IDLE_AFTER_DAYS="${IDLE_AFTER_DAYS:-30}"
. "$REPO/scripts/status.sh"
trap 'STATUS_FAILED_LINE=$LINENO; STATUS_FAILED_CMD=$BASH_COMMAND' ERR
trap 'rc=$?; status_finish "$rc"' EXIT

compose() {
  docker compose --project-directory "$REPO" -f "$REPO/docker-compose.yml" "$@"
}

echo "$(date '+%F %T') 开始孤独进化体抓取"
run_step "抓取并导入" crawl_with_receipt research-crawl-wechat --source "$SOURCE" --idle-after "$IDLE_AFTER_DAYS"

echo "$(date '+%F %T') 下载外链图片"
run_step "下载外链图片" compose_exec app research-fetch-images --limit 200

echo "$(date '+%F %T') 处理新文章"
run_step "处理新文章" process_new "$SOURCE"

status_ok "孤独进化体抓取完成"
