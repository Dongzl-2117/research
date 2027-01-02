"""从标准输入读迁移的 SQL：每句都只是建表、加列、加索引、写注释、改自动清理的间隔就退出 0；有别的退出 1，说是哪句。

scripts/deploy.sh 用它决定上线前要不要现备份一份。只加东西的迁移动不了已有的数据，一天内有成功的备份就够了。
一份导出 2 GB，12-25 一天合了 12 个带迁移的提交，每个上线前都备一份，把 Mac mini 的盘写满了。
认不出来的写法（函数、DO 块、改列、删约束、写数据）都算会动数据，照样先备份。

在 Mac mini 自带的 python3（3.9）上跑，只用标准库。
"""

import re
import sys

_QUOTED = re.compile(r"""'(?:[^']|'')*'|"[^"]*"|--[^\n]*|/\*.*?\*/""", re.S)
# 换成 $ 的都当作认不出来：双引号里的名字、$$ 包着的函数体、E'…\'…' 这种转义。
_UNKNOWN = "$"
_CREATE = re.compile(
    r"CREATE TABLE IF NOT EXISTS [\w.]+ ?\(.*\)"
    r"|CREATE (?:UNIQUE )?INDEX (?:CONCURRENTLY )?IF NOT EXISTS .+"
    r"|COMMENT ON .+",
    re.I,
)
_ALTER = re.compile(r"ALTER TABLE (?:IF EXISTS )?[\w.]+ (.+)", re.I)
# 后一种是改这张表多久自动清理一次，不动数据。
_ADD_COLUMN = re.compile(
    r"ADD COLUMN IF NOT EXISTS \w+ .+"
    r"|SET ?\( ?autovacuum_\w+ ?= ?[\d.]+(?: ?, ?autovacuum_\w+ ?= ?[\d.]+)* ?\)", re.I,
)


def statements(sql):
    """去掉注释、把引号里的字换成空串，再按分号切开，空白并成一个空格。"""
    kinds = {"'": "''", '"': _UNKNOWN}
    plain = _QUOTED.sub(lambda found: kinds.get(found[0][0], " "), sql.replace("\\'", _UNKNOWN))
    return [text for text in (" ".join(part.split()) for part in plain.split(";")) if text]


def _clauses(text):
    """ALTER TABLE 后面用逗号隔开的几项，括号里的逗号不算。"""
    parts, depth = [""], 0
    for char in text:
        depth += {"(": 1, ")": -1}.get(char, 0)
        if char == "," and depth == 0:
            parts.append("")
        else:
            parts[-1] += char
    return [part.strip() for part in parts]


def only_adds(statement):
    if _UNKNOWN in statement:
        return False
    if _CREATE.fullmatch(statement):
        return True
    alter = _ALTER.fullmatch(statement)
    return bool(alter) and all(_ADD_COLUMN.fullmatch(clause) for clause in _clauses(alter[1]))


def main():
    found = statements(sys.stdin.read())
    if not found:
        print("没有读到迁移", file=sys.stderr)
        return 1
    for statement in found:
        if not only_adds(statement):
            print(statement[:200])
            return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
