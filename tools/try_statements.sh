#!/bin/sh
# 临时：try_statements.sh，源码解在 /tmp/t 里、短句的包解在 /tmp/t/said 里。合并前删掉。
here=$(cd "$(dirname "$0")" && pwd)
export PYTHONPATH="$here/../src"
python "$here/try_statements.py" /tmp/t/said try_said_graded.txt try_said_known.txt > /tmp/o1 &
python "$here/try_statements.py" /tmp/t/said try_said_talk.txt > /tmp/o2
wait
cat /tmp/o1 /tmp/o2
python "$here/try_statements.py" /tmp/t/said time:try_said_time.txt
