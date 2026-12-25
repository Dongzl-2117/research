#!/bin/sh
# 临时：try_all.sh 旧提交 新提交 清单…，每个问法新旧各排一遍第一页，不管认得一不一样。合并前删掉。
old=/tmp/t/research-$1/src
new=/tmp/t/research-$2/src
py=/tmp/t/research-$2/tools/try_pages.py
shift 2
PYTHONPATH=$old python $py page "$@" > /tmp/p1 &
PYTHONPATH=$new python $py page "$@" > /tmp/p2
wait
python $py join /tmp/p1 /tmp/p2
