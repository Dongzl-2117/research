#!/bin/sh
# 临时：try_pages.sh 旧提交 新提交，两份源码都解在 /tmp/t 里。合并前删掉。
old=/tmp/t/research-$1/src
new=/tmp/t/research-$2/src
py=/tmp/t/research-$2/tools/try_pages.py
lists="asked try_questions.txt try_asks.txt try_named.txt try_named2.txt try_names3.txt"
PYTHONPATH=$old python $py read $lists > /tmp/r1
PYTHONPATH=$new python $py read $lists > /tmp/r2
python $py both /tmp/r1 /tmp/r2 > /tmp/changed
echo "问法 $(wc -l < /tmp/r2)，认得不一样的 $(wc -l < /tmp/changed)"
PYTHONPATH=$old python $py page /tmp/changed > /tmp/p1 &
PYTHONPATH=$new python $py page /tmp/changed > /tmp/p2
wait
python $py join /tmp/p1 /tmp/p2
