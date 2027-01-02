#!/bin/bash
# 夜间补齐：Stratechery 抓取、Stratechery 发布时刻、外链图片、中英对照重签、旧文章重切、观点、摘要、段落打分、论点、公司页各补一批，可选图片文字（OCR）。每一步有篇数上限，
# 观点和摘要还有时间上限，跑不完的下一晚接着补。白天和部署时都不跑。
# 识图紧跟在外链图片后面：当天的截图帖先识出字，向量、观点、摘要第一遍就读得到。
# 某一步失败不影响后面的步骤；结果写进 data/status/nightly.json，有步骤失败或两天没跑成时 docker compose exec app research-status 会报出来。
#
#   scripts/nightly.sh
#   VIEWS_LIMIT=200 DIGEST_LIMIT=200 MINUTES=300 scripts/nightly.sh
#   NIGHTLY_OCR=1 scripts/nightly.sh        # 在 app 容器里走站内 LLM 识图（默认 Grok）
#   THESES_LIMIT=0 scripts/nightly.sh       # 不更新公司页的主要论点
#   PAGES_REFRESH=0 scripts/nightly.sh      # 新资料进来不改公司页
set -Euo pipefail

REPO="${REPO:-$(cd "$(dirname "$0")/.." && pwd)}"
IMAGES_LIMIT="${IMAGES_LIMIT:-300}"
VIEWS_LIMIT="${VIEWS_LIMIT:-60}"
DIGEST_LIMIT="${DIGEST_LIMIT:-80}"
OCR_LIMIT="${OCR_LIMIT:-400}"
NIGHTLY_OCR="${NIGHTLY_OCR:-0}"
# 语义检索的向量：每晚最多补这么多块（没配 EMBEDDING_BASE_URL 时这一步什么都不做）。
EMBED_LIMIT="${EMBED_LIMIT:-50000}"
# 旧文章照现在的清洗规则重切：每晚最多这么多篇，不调模型。设 0 不切。
CLEAN_LIMIT="${CLEAN_LIMIT:-300}"
# 公司页「主要论点」：上次归完满四周、又多了三条以上新判断的公司，把新判断并进去，没变的不动。每晚最多这么多家，
# 一个月最多花 1 美元（researchlib/theses_spend.py）。设 0 不更新。
THESES_LIMIT="${THESES_LIMIT:-3}"
# 新进来的文章、财报里有页面上没有的，公司页改那几句（research-company-page --refresh）。没有新资料不调模型。
# 每月花费的上限在 researchlib/company_page/page_spend.py。设 0 不改。
PAGES_REFRESH="${PAGES_REFRESH:-1}"
# 段落讲没讲生意的分（检索排序用）：每晚最多打这么多篇。新文章一晚几十篇、几分钱；全库 11-18 打过一遍，
# 失败冷却到期的长文也由这一步补，一篇几千块的飞书长文约 0.6 美元。设 0 不打。
MECHANISM_LIMIT="${MECHANISM_LIMIT:-200}"
# 观点和摘要各自最多跑这么多分钟（Grok high 推理一篇要一两分钟）。
MINUTES="${MINUTES:-150}"
TASK=nightly
. "$REPO/scripts/status.sh"
trap 'rc=$?; status_finish "$rc"' EXIT

compose() {
  docker compose --project-directory "$REPO" -f "$REPO/docker-compose.yml" "$@"
}

failed=""
summaries=""
step() {
  # step 名字 命令…：跑一步，失败只记下来（带错误输出的最后一行），接着跑下一步。
  local name="$1"
  shift
  local err rc last summary
  err="$(mktemp "${TMPDIR:-/tmp}/research-nightly.XXXXXX")"
  echo "$(date '+%F %T') 开始：${name}"
  if "$@" 2> "$err"; then
    cat "$err" >&2
    summary="$(grep '^夜间统计 ' "$err" | tail -n 1 || true)"
    [ -z "$summary" ] || summaries="${summaries}；${name}：${summary#夜间统计 }"
    rm -f "$err"
    echo "$(date '+%F %T') 完成：${name}"
    return 0
  else
    rc=$?
  fi
  cat "$err" >&2
  last="$(grep -v '^[[:space:]]*$' "$err" | tail -n 1 || true)"
  rm -f "$err"
  echo "$(date '+%F %T') 失败：${name}（退出码 ${rc}）" >&2
  failed="${failed}${failed:+；}${name}（退出码 ${rc}${last:+：}${last}）"
}

# 模型账户的余额还够用几天（research-llm-balance，不花钱），写进 status/llm-balance.json，快用完了提前几天报。
# 退出码 4 是快用完了：今晚不识积压的图，剩下的留给提问和新文章，充了值的那一晚接着识。
balance_rc=0
compose_exec app research-llm-balance || balance_rc=$?

# Stratechery 读订阅的个人 RSS（.env 的 STRATECHERY_RSS_URL），库里没有的写归档、导入。放在最前面：
# 新文章当晚就有图、向量、观点和摘要。Thompson 北京时间傍晚发文，这一步凌晨跑，当天的都赶得上。
# 没设地址时这一步跳过、不算失败（未配置）；设了却读不到（地址失效、订阅过期）记成失败，research-status 会报。
if compose_exec app sh -c 'test -n "${STRATECHERY_RSS_URL:-}"' 2>/dev/null; then
  step "Stratechery 抓取" crawl_with_receipt research-crawl-stratechery
  # 这次新抓的当场译制、识图、整理判断、写摘要、给段落打分（research-process-new，见 status.sh 的 process_new）：
  # 不占后面观点、摘要、打分每晚的篇数上限，也不和积压一起排队。
  step "Stratechery 新文章" process_new stratechery
else
  echo "$(date '+%F %T') 跳过：Stratechery 抓取（.env 没设 STRATECHERY_RSS_URL）"
fi
# Stratechery 的待译队列：上一步已经点名译了今晚新抓的，这里补以前没译完、冷却到期的，最多 STRATECHERY_TRANSLATE_LIMIT 篇
# （调模型、花钱；Zhilin 11-18：抓进来的都译，上限只防意外；设 0 不译）。凌晨不在 DeepSeek 高峰价时段；4 篇同时译。
STRATECHERY_TRANSLATE_LIMIT="${STRATECHERY_TRANSLATE_LIMIT:-50}"
if [ "$STRATECHERY_TRANSLATE_LIMIT" -gt 0 ] 2>/dev/null; then
  step "Stratechery 译制" compose_exec app research-translate --source stratechery --limit "$STRATECHERY_TRANSLATE_LIMIT" --workers 4 --fail-partial
fi
# 归档只记了日期的 Stratechery 按官网接口补上钟点（不调模型；都有了就不连官网），新导入的第二天就有。
step "Stratechery 发布时刻" compose_exec app research-stratechery-times
# 会员源里的链接写的是它自己的跳转地址：逐个问一遍去哪里，页面上换成那个网址，库里有的点开就在站内（不调模型）。
step "Stratechery 链接去向" compose_exec app research-link-targets
# 新地址大半下不来（代理、图床出了问题）时 --exit-code 让它退出码 3，这一步记成失败，原因那句进 nightly.json。
# 以前它总是退出码 0：11-09 夜里 300 个新地址一张没下下来，夜间补齐照样报成功。
step "外链图片" compose_exec app research-fetch-images --limit "$IMAGES_LIMIT" --exit-code
if [ "$NIGHTLY_OCR" = "1" ] && [ "$balance_rc" -eq 4 ]; then
  NIGHTLY_OCR=0
  summaries="${summaries}；图片文字：余额快用完了，今晚没识"
  echo "$(date '+%F %T') 跳过：图片文字（模型余额快用完了）"
fi
# 以前识图排在最后：当天的截图帖先拿一行正文抽观点（白花一次），第二晚识了字才重抽；图片文字块也要等一晚才有向量。
if [ "$NIGHTLY_OCR" = "1" ]; then
  step "图片文字" compose_exec app research-ocr --engine vision --limit "$OCR_LIMIT" --max-minutes "$MINUTES" --fail-empty
fi
# 中英对照回执：同一来源的统计（重复的图、文末模板行）变了，旧文章的对照页会悄悄退成两份全文。
# 不调模型重签；中文文章被当成英文译过的删掉误译（一晚最多 20 篇）；只差几段的当场调模型补
# （一晚最多 5 篇，花 DeepSeek 的钱，一篇一般几分钱以内）。剩下要人定的写进 status/translate-resign.json，research-status 会报。
step "中英对照重签" compose_exec app research-translate-resign
# 清洗、切段的规则改了，或者又认出一句每篇都贴的推销，旧文章的段落自己不会变：照现在的规则看一遍，字不一样的重切。
if [ "$CLEAN_LIMIT" -gt 0 ] 2>/dev/null; then
  step "旧文章重切" compose_exec app research-clean --limit "$CLEAN_LIMIT"
fi
step "语义向量" compose_exec app research-embed --limit "$EMBED_LIMIT"
step "观点" compose_exec app research-views --limit "$VIEWS_LIMIT" --max-minutes "$MINUTES" --fail-empty
step "摘要" compose_exec app research-digest --limit "$DIGEST_LIMIT" --max-minutes "$MINUTES" --fail-empty
# 打分放在摘要后面：前面几步的时间上限先用完，打分只问一档低思考，按块分批，一篇只问几次。
if [ "$MECHANISM_LIMIT" -gt 0 ] 2>/dev/null; then
  step "段落打分" compose_exec app research-mechanism --limit "$MECHANISM_LIMIT" --workers 4 --effort low --max-minutes "$MINUTES" --fail-empty
fi
if [ "$THESES_LIMIT" -gt 0 ] 2>/dev/null; then
  step "论点" compose_exec app research-theses --refresh --limit "$THESES_LIMIT"
fi
# 排在向量、观点后面：找哪几段讲到这家公司、跟页面上哪几句像，要用今晚刚补的向量和判断。
if [ "$PAGES_REFRESH" = "1" ]; then
  step "公司页" compose_exec app research-company-page --refresh
fi
# 新译好的 Stratechery 文章，判断底下的英文原话从译文里配上那一句中文。不调模型，几秒钟。
step "原话配中文" compose_exec app research-quote-chinese
# 文章里整段引来的话是谁的。不调模型，几秒钟。
step "引来的话" compose_exec app research-quote-blocks

if [ -n "$failed" ]; then
  status_fail "失败的步骤：${failed}${summaries}"
  exit 1
fi
parts="Stratechery 抓取、Stratechery 发布时刻、外链图片"
[ "$NIGHTLY_OCR" = "1" ] && parts="${parts}、图片文字"
parts="${parts}、中英对照重签"
[ "$CLEAN_LIMIT" -gt 0 ] 2>/dev/null && parts="${parts}、旧文章重切"
parts="${parts}、语义向量、观点、摘要"
[ "$MECHANISM_LIMIT" -gt 0 ] 2>/dev/null && parts="${parts}、段落打分"
[ "$THESES_LIMIT" -gt 0 ] 2>/dev/null && parts="${parts}、论点"
[ "$PAGES_REFRESH" = "1" ] && parts="${parts}、公司页"
parts="${parts}、原话配中文、引来的话"
status_ok "${parts}${summaries}"
