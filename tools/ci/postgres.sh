#!/bin/bash
# CI 里起测试用的 Postgres（自己建镜像，带 zhparser 和 pgvector），再建好要用的库。
#
#   tools/ci/postgres.sh research_test
set -euo pipefail

python tools/ci/annotate.py "数据库镜像" -- docker compose up -d --build db
for _ in $(seq 1 90); do
  if docker compose exec -T db pg_isready -U research -d research; then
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
