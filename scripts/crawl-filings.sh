#!/bin/bash
# 公司财报每天查一次（launchd 22:10，香港时间）：容器里的 research-crawl-filings 到港交所披露易、巨潮资讯网、美国证监会
# 看 config/filings.yaml 里的公司有没有新财报，下载、转成文字、入库，段落的向量用本机的服务当场算。
# 这一步不调模型，不花钱。港股在收盘后、A 股多在傍晚到夜里挂出来，22:10 能赶上当天的大部分，更晚的第二天补；美股在
# 香港的清晨挂出来，当晚就有。.env 里没设 SEC_CONTACT_EMAIL 时不查美股。
# 一次最多做 MAX_MINUTES 分钟，没做完的下次接着做，新发的先做。转换程序改过（convert.VERSION 加了一）以后，
# 库里用旧程序转的那两百来份也在这里自己重转（--redo），排在新财报后面，一两天做完。
# 偶尔一次查不到、下不来不算失败，第二天自己补；连着三次没成，或者一家都没查到，才记成失败。
# 抓完以后，公司页概览上新摆出来的英文原因配一份中文（research-filings-chinese，调模型）：头一次五十来句两三美分，平常没有
# 要译的。模型不通、没有凭证不算失败，页面照旧摆英文，第二天再补。
# 再给出了新财报的公司重挑概览头一块「公司自述」、论点下面的「公司说」、搜索里公司答的五样（research-filings-words，
# 调模型）：三样一共一家七八美分，每样一晚最多 12 家，平常一两家。没挑成的照旧摆上一次的，也不算失败。
# 再查财报以外的文件（research-crawl-disclosures，不调模型）：港股年报里讲生意的几章、招股书、公司在两份财报中间登的公告
# （美股的是 8-K）、深市公司回答投资者的记录、业绩电话会和投行大会访谈的逐字稿，转好入库，最多做 PAPERS_MINUTES 分钟。平常
# 一晚没有几份，某一种的转换程序改过才要重转一遍。
# 美股的公告原文是英文，给新来的写中文标题和列表里那一句（research-filings-headlines，调模型）：一份 0.2 到 0.3 美分，一个
# 月五份上下。排在译正文前面：标题换了译文要重认一遍。
# 最后把新登的英文逐字稿、美股公告译成中文（research-translate，调模型）：和别的新文章一样当场译，逐字稿一份 7 到 10 美分，一
# 季十五份上下，公告一份不到 1 美分，一次最多 SPOKEN_LIMIT 份。没译完的先摆英文，第二天接着译。
# 再给新来的英文财报整份配中文（research-filings-translate，调模型）：一份几分到一两角钱，一次最多 FILINGS_ZH_LIMIT 份。译文
# 由程序核数、核单位，不对的自己重译，还不对的段只摆英文，不用人看。
# 财报不进「处理新文章」：不写摘要、不抽判断、不打分。见 docs/filings.md。
#   scripts/crawl-filings.sh
#   MAX_MINUTES=0 scripts/crawl-filings.sh   # 不限时，一次做完
set -Eeuo pipefail

REPO="${REPO:-$(cd "$(dirname "$0")/.." && pwd)}"
MAX_MINUTES="${MAX_MINUTES:-90}"
PAPERS_MINUTES="${PAPERS_MINUTES:-30}"
SPOKEN_LIMIT="${SPOKEN_LIMIT:-20}"
FILINGS_ZH_LIMIT="${FILINGS_ZH_LIMIT:-30}"
TASK=crawl-filings
. "$REPO/scripts/status.sh"
trap 'STATUS_FAILED_LINE=$LINENO; STATUS_FAILED_CMD=$BASH_COMMAND' ERR
trap 'rc=$?; status_finish "$rc"' EXIT

compose() {
  docker compose --project-directory "$REPO" -f "$REPO/docker-compose.yml" "$@"
}

pick_words() {
  local rc=0
  compose_exec app research-filings-words || rc=$?
  case "$rc" in
    2 | 3) echo "公司自己的话这次没挑成（退出码 ${rc}：没有凭证、余额不足或者接口不通），第二天再挑" ;;
    *) return "$rc" ;;
  esac
}

write_headlines() {
  local rc=0
  compose_exec app research-filings-headlines --workers 4 || rc=$?
  case "$rc" in
    2 | 3) echo "公告的标题这次没写成（退出码 ${rc}：余额不足或者接口不通），先照旧，第二天再写" ;;
    *) return "$rc" ;;
  esac
}

translate_spoken() {
  local rc=0
  compose_exec app research-translate --source company-disclosures --limit "$SPOKEN_LIMIT" --workers 4 --fail-partial || rc=$?
  case "$rc" in
    1) echo "有几份逐字稿、美股公告没译完，先摆英文，第二天接着译" ;;
    2) echo "逐字稿、美股公告这次没译（没有凭证或者余额不足），第二天再译" ;;
    *) return "$rc" ;;
  esac
}

translate_filings() {
  local rc=0
  compose_exec app research-filings-translate --limit "$FILINGS_ZH_LIMIT" --workers 4 --off-peak || rc=$?
  case "$rc" in
    2 | 3) echo "英文财报这次没译完（退出码 ${rc}：余额不足或者接口不通），先摆英文，第二天接着译" ;;
    *) return "$rc" ;;
  esac
}

echo "$(date '+%F %T') 开始查新财报（最多做 ${MAX_MINUTES} 分钟）"
run_step "抓取、转换并入库" compose_exec app research-crawl-filings --redo --max-minutes "$MAX_MINUTES"
run_step "给概览上的英文原因配中文" compose_exec app research-filings-chinese
run_step "挑公司自己的话" pick_words
run_step "查年报、招股书、公告、投资者问答、逐字稿" compose_exec app research-crawl-disclosures --redo --max-minutes "$PAPERS_MINUTES"
run_step "给公告写标题" write_headlines
run_step "译新登的逐字稿、美股公告" translate_spoken
run_step "给英文财报配中文" translate_filings

status_ok "公司财报抓取完成"
