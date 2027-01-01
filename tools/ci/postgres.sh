#!/bin/bash
# CI 里起测试用的 Postgres（自己建镜像，带 zhparser 和 pgvector），再建好要用的库。
#
#   tools/ci/postgres.sh research_test
set -euo pipefail

python tools/ci/annotate.py "数据库镜像" -- docker compose up -d --build db
# 新建的库先起一个临时的 Postgres 跑初始化脚本，只听 socket，跑完关掉再正式起。问 socket 会把临时的当成好了，
# 接着建库正赶上它关机（2027-01-01 的 #684）。正式的才听 TCP，所以问 127.0.0.1。
for _ in $(seq 1 90); do
  if docker compose exec -T db pg_isready -h 127.0.0.1 -U research -d research; then
    for name in "$@"; do
      docker compose exec -T db psql -U research -d research -tAc "SELECT 1 FROM pg_database WHERE datname = '$name'" | grep -q 1 \
        || docker compose exec -T db psql -U research -d research -c "CREATE DATABASE $name OWNER research;"
    done
    exit 0
  fi
  sleep 2
done
docker compose logs db
echo "::error title=数据库::Postgres 三分钟内没有起来"
exit 1
