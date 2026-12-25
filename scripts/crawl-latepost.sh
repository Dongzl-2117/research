#!/bin/bash
# 晚点LatePost 每天抓两次（launchd 08:30、20:30，香港时间）：容器里的 research-crawl-wechat 向极致了查最新一页
# （每次约 0.14 元），新文章的正文从公众号原文页取（取不到才用极致了的正文，每篇约 0.03 元），写进
# data/inbox/latepost 并导入（--origin crawl）；再下载外链图片，这次新进来的文章当场识图、整理判断、写摘要、
# 给段落打分（research-process-new，不等夜间、不避开高峰价）。
# 正文是极致了的那些（图的位置是估的，图片消息一张图都没有），每次再按原文页摆图、补图几十篇
# （research-place-wechat-images，只下网页，不花钱；都看过以后一篇也不取）。
# 平时只查最新一页，不翻历史；停过几天、最新一页全是没抓过的，才接着往前翻到接上库里的为止（每页约 0.14 元，最多 10 页）。
# 每个月另外多往前核 LOOK_BACK_PAGES 页一次（每页约 0.14 元），补中间漏掉的；这个月核完就不再核。
# 全量回填是 research-crawl-wechat --source latepost --list-only / --backfill，
# 不在这个脚本里，部署和定时任务都不会跑。见 docs/ingest.md「晚点LatePost」。
# 极致了 key 和方伟公众号、孤独进化体共用：仓库根 .env 的 DAJIALA_KEY，docker compose 透传进容器。
#   scripts/crawl-latepost.sh
#   MAX_NEW=10 scripts/crawl-latepost.sh
#   LOOK_BACK_PAGES=0 scripts/crawl-latepost.sh   # 不做每月那次往前核
#   PROCESS_NEW=0 scripts/crawl-latepost.sh    # 只抓取导入，新文章留给夜间
set -Eeuo pipefail

REPO="${REPO:-$(cd "$(dirname "$0")/.." && pwd)}"
SOURCE=latepost
MAX_NEW="${MAX_NEW:-10}"
LOOK_BACK_PAGES="${LOOK_BACK_PAGES:-4}"
PLACE_LIMIT="${PLACE_LIMIT:-60}"
TASK=crawl-latepost
. "$REPO/scripts/status.sh"
trap 'STATUS_FAILED_LINE=$LINENO; STATUS_FAILED_CMD=$BASH_COMMAND' ERR
trap 'rc=$?; status_finish "$rc"' EXIT

compose() {
  docker compose --project-directory "$REPO" -f "$REPO/docker-compose.yml" "$@"
}

echo "$(date '+%F %T') 开始晚点LatePost抓取（这次最多 ${MAX_NEW} 篇新文章）"
run_step "抓取并导入" crawl_with_receipt research-crawl-wechat --source "$SOURCE" --max-new "$MAX_NEW" \
  --monthly-look-back "$LOOK_BACK_PAGES"

echo "$(date '+%F %T') 正文取自极致了的，按原文页摆图、补图（这次最多 ${PLACE_LIMIT} 篇）"
run_step "按原文页摆图" compose_exec app research-place-wechat-images --source "$SOURCE" --limit "$PLACE_LIMIT"

echo "$(date '+%F %T') 下载外链图片"
run_step "下载外链图片" compose_exec app research-fetch-images --limit 200

# 只处理这次抓进来的（按导入回执）。历史回填另由 research-ingest-wechat 导入，不经过这里，
# 导入的几千篇由夜间任务按每晚上限补，不会在这里一次做完。
echo "$(date '+%F %T') 处理新文章"
run_step "处理新文章" process_new "$SOURCE"

status_ok "晚点LatePost抓取完成"
