#!/bin/bash
# 方伟公众号每天抓两次（launchd 08:10、20:10）：容器里的 research-crawl-wechat 向极致了查最新文章（每次约 0.14 元），
# 新文章的正文从公众号原文页取，图就在原文的位置（取不到才用极致了的正文，每篇约 0.03 元），写进
# data/inbox/fangwei-mp 并导入（--origin crawl）；再下载外链图片，新文章当场识图、整理判断、写摘要、给段落打分
# （research-process-new，不等夜间、不避开高峰价）。和孤独进化体同一条路。
# 极致了 key 是仓库根 .env 的 DAJIALA_KEY，docker compose 透传进容器。
# 11 月 7 日以前用的 data/inbox/fangwei-mp/dl.py（不在仓库里）取的是极致了按段估图位置的正文，现在不再调用；
# 它写下的归档留在 data/inbox/fangwei-mp，research-crawl-wechat 每次照旧把整个目录重新导入。
# 那些老文章的图，每次再按公众号原文页挪回原位几十篇（research-place-wechat-images，只下网页，不花钱）。
# 平时只查最新一页。停过几天、最新一页全是没抓过的，接着往前翻到接上库里的为止（最多 10 页），一次取不完先取最早的。
# 每个月另外多往前核 LOOK_BACK_PAGES 页一次（每页约 0.14 元），补中间漏掉的；这个月核完就不再核。
#   scripts/crawl-fangwei-mp.sh
#   MAX_NEW=10 scripts/crawl-fangwei-mp.sh
#   LOOK_BACK_PAGES=0 scripts/crawl-fangwei-mp.sh   # 不做每月那次往前核
#   PLACE_LIMIT=0 scripts/crawl-fangwei-mp.sh   # 这次不摆老文章的图
#   PROCESS_NEW=0 scripts/crawl-fangwei-mp.sh   # 只抓取导入，新文章留给夜间
set -Eeuo pipefail

REPO="${REPO:-$(cd "$(dirname "$0")/.." && pwd)}"
SOURCE=fangwei-mp
MAX_NEW="${MAX_NEW:-5}"
LOOK_BACK_PAGES="${LOOK_BACK_PAGES:-4}"
PLACE_LIMIT="${PLACE_LIMIT:-50}"
TASK=crawl-fangwei-mp
. "$REPO/scripts/status.sh"
trap 'STATUS_FAILED_LINE=$LINENO; STATUS_FAILED_CMD=$BASH_COMMAND' ERR
trap 'rc=$?; status_finish "$rc"' EXIT

compose() {
  docker compose --project-directory "$REPO" -f "$REPO/docker-compose.yml" "$@"
}

echo "$(date '+%F %T') 开始方伟公众号抓取（这次最多 ${MAX_NEW} 篇新文章）"
run_step "抓取并导入" crawl_with_receipt research-crawl-wechat --source "$SOURCE" --max-new "$MAX_NEW" \
  --monthly-look-back "$LOOK_BACK_PAGES"

echo "$(date '+%F %T') 老文章的图按原文页摆（这次最多 ${PLACE_LIMIT} 篇）"
run_step "老文章摆图" compose_exec app research-place-wechat-images --source "$SOURCE" --limit "$PLACE_LIMIT"

echo "$(date '+%F %T') 下载外链图片"
run_step "下载外链图片" compose_exec app research-fetch-images --limit 200

echo "$(date '+%F %T') 处理新文章"
run_step "处理新文章" process_new "$SOURCE"

status_ok "方伟公众号抓取完成"
