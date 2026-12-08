#!/bin/bash
# Cloudflare 隧道常驻：launchd 任务 com.zldong.research.tunnel（scripts/install-launchd.sh 装，KeepAlive）跑这个脚本。
# 以前隧道是在终端里手动起的 cloudflared，进程一没（关了终端、重启、崩溃）网站就 1033，要有人上 Mac mini 再起。
# 现在 launchd 看着：登录后自己起，退出了隔 30 秒再起。
#
# 已经有一个 cloudflared 在跑隧道（手动起的、别的服务起的）就不另起一份，每分钟看一眼，它退出了再接手。
# 两份同时连也不会出错（Cloudflare 当成两个副本），只是没必要。
#
# 代理把整机 DNS 弄挂的时候（见 AGENTS.md「停站」那条）这里也连不上，launchd 会一直重试，网络回来自己连上。
set -u

token="${TUNNEL_TOKEN_FILE:-$HOME/.cloudflared/investment.token}"
bin="$(command -v cloudflared || true)"
if [ -z "$bin" ]; then
  echo "$(date '+%F %T') 找不到 cloudflared（PATH=${PATH}），5 分钟后再试" >&2
  sleep 300
  exit 1
fi
if [ ! -r "$token" ]; then
  echo "$(date '+%F %T') 读不到隧道凭证 ${token}，5 分钟后再试" >&2
  sleep 300
  exit 1
fi

waited=0
while pgrep -f 'cloudflared.*tunnel.*run' > /dev/null 2>&1; do
  if [ "$waited" = "0" ]; then
    echo "$(date '+%F %T') 已经有 cloudflared 在跑隧道，等它退出再接手" >&2
    waited=1
  fi
  sleep 60
done

echo "$(date '+%F %T') 起隧道：${bin}" >&2
exec "$bin" tunnel --protocol http2 --no-autoupdate run --token-file "$token"
