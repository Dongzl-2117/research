#!/bin/sh
# 临时：try_statements.sh，源码解在 /tmp/t 里、短句的包解在 /tmp/t/said 里。合并前删掉。
here=$(cd "$(dirname "$0")" && pwd)
export PYTHONPATH="$here/../src"
python "$here/try_statements.py" page /tmp/t/said \
  "try_said_graded.txt:0/0/said,0.85/40/both,0.85/40/said,1/40/both,0.7/40/both,1/80/both" > /tmp/o1 &
python "$here/try_statements.py" page /tmp/t/said \
  "try_said_known.txt:0/0/said,0.85/40/both,1/40/both" "try_said_talk.txt:0/0/said,0.85/40/both" > /tmp/o2
wait
cat /tmp/o1 /tmp/o2
