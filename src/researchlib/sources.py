"""来源白名单。不在配置里或未启用的来源，导入必须拒绝。"""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

import yaml

# C 写的那一份读法，结果一样，用时约十分之一；没带它的环境用 Python 的。
_YAML = getattr(yaml, "CSafeLoader", yaml.SafeLoader)
SOURCE_ID = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
KINDS = frozenset({"wechat_mp", "zsxq", "feishu", "markdown", "filing", "disclosure"})
# 财报：一期一份，有报表。
REPORT_KINDS = frozenset({"filing"})
# 公司发的官方文件，没有作者的看法：不抽判断、不归论点，也不当某位作者的文章写摘要、打分。disclosure 是财报以外的，
# 招股书、投资者问答这些：没有报告期，也没有报表，要数的、要「最近一期」的只找 REPORT_KINDS。
OFFICIAL_KINDS = REPORT_KINDS | {"disclosure"}


class SourceRejected(Exception):
    """整次导入被白名单拒绝。退出码 2。"""


@dataclass(frozen=True)
class Column:
    """来源里另算一个名字的栏目（``bylines.py``）：文末贴的牌子上写着 sign，网站上写 name，note 是给读者的一句说明。"""

    sign: str
    name: str
    note: str


@dataclass(frozen=True)
class Source:
    id: str
    name: str
    author: str
    kind: str
    enabled: bool
    description: str = ""
    # True：首页按天和 /days。False：只进作者、公司、检索、问库（飞书文库）。
    timeline: bool = True
    # >0：正文（不含评论、空白）不足这么多字的帖子入库时标 hidden=short_post。改了以后启动时重标已入库的。
    min_chars: int = 0
    # 星主在平台上的其他显示名（星球昵称）。发帖人是 author 或这些名字的算原创，不当网友帖。
    poster_names: tuple[str, ...] = ()
    # 作者在他贴的截图里还用过的名字（微信、微信读书、群昵称）。只用来认图里哪几句是他说的，不用来认帖子和评论是谁发的。
    picture_names: tuple[str, ...] = ()
    # 星主在平台上的账户 ID（知识星球的 user_id）。写了以后，带发帖人 ID 的帖子只按 ID 认星主，
    # 昵称再像也不算；没有 ID 的旧帖才按昵称（author、poster_names 完全相等）认。
    owner_ids: tuple[str, ...] = ()
    # 公众号原始 ID（gh_ 开头）。写了才能用 research-crawl-wechat 定时抓取。
    ghid: str = ""
    # 极致了列表返回的公众号名。站内展示名可以不同。
    wechat_nickname: str = ""
    # 读者平时怎么叫这位作者（「Thompson」「晚点」）。搜索、提问时写它等于写了 author（retrieval._in_full）。
    called: tuple[str, ...] = ()
    # True：登采访，正文里标着谁在开口。公司判断写是谁说的，受访的人的话不记在作者名下（speakers.py）。
    interviews: bool = False
    # 另成一栏的文章换个名字，和这个来源别的文章分开算（bylines.py）。
    columns: tuple[Column, ...] = ()


def load_sources(path: Path) -> list[Source]:
    raw = yaml.load(path.read_text(encoding="utf-8"), Loader=_YAML) or {}
    items = raw.get("sources")
    if not isinstance(items, list) or not items:
        raise ValueError(f"{path} 里没有 sources 列表")
    sources: list[Source] = []
    seen: set[str] = set()
    for item in items:
        if not isinstance(item, dict):
            raise ValueError(f"{path} 的 sources 项必须是映射")
        source_id = str(item.get("id", "")).strip()
        kind = str(item.get("kind", "")).strip()
        name = str(item.get("name", "")).strip()
        author = str(item.get("author", "")).strip()
        if not SOURCE_ID.match(source_id):
            raise ValueError(f"非法来源 id: {source_id!r}")
        if source_id in seen:
            raise ValueError(f"重复的来源 id: {source_id}")
        if kind not in KINDS:
            raise ValueError(f"{source_id} 的 kind 必须是 {sorted(KINDS)} 之一")
        if not name or not author:
            raise ValueError(f"{source_id} 缺少 name 或 author")
        seen.add(source_id)
        sources.append(
            Source(
                id=source_id,
                name=name,
                author=author,
                kind=kind,
                enabled=bool(item.get("enabled", False)),
                description=str(item.get("description") or ""),
                timeline=_timeline_flag(item, kind, source_id),
                min_chars=int(item.get("min_chars") or 0),
                poster_names=_names(item, "poster_names", source_id),
                picture_names=_names(item, "picture_names", source_id),
                owner_ids=_owner_ids(item, source_id),
                ghid=str(item.get("ghid") or "").strip(),
                wechat_nickname=str(item.get("wechat_nickname") or "").strip(),
                called=_names(item, "called", source_id),
                interviews=item.get("interviews") is True,
                columns=_columns(item, source_id),
            )
        )
    return sources


def _names(item: dict, key: str, source_id: str) -> tuple[str, ...]:
    value = item.get(key)
    if value is None:
        return ()
    if isinstance(value, str):
        value = [value]
    if not isinstance(value, list):
        raise ValueError(f"{source_id} 的 {key} 必须是名字列表")
    return tuple(str(name).strip() for name in value if str(name).strip())


def _columns(item: dict, source_id: str) -> tuple[Column, ...]:
    found = []
    for one in item.get("columns") or []:
        told = [str(one.get(key) or "").strip() for key in ("sign", "name", "note")] if isinstance(one, dict) else [""]
        if not all(told):
            raise ValueError(f"{source_id} 的 columns 每一项都要写 sign（牌子上的字）、name、note（给读者的说明）")
        found.append(Column(*told))
    return tuple(found)


def _owner_ids(item: dict, source_id: str) -> tuple[str, ...]:
    """账户 ID 一律按字符串比：YAML 里写成数字也行，导入时 poster_id 存的是字符串。"""
    value = item.get("owner_ids")
    if value is None:
        return ()
    if isinstance(value, (str, int)) and not isinstance(value, bool):
        value = [value]
    if not isinstance(value, list) or any(isinstance(v, (bool, float, dict, list)) for v in value):
        raise ValueError(f"{source_id} 的 owner_ids 必须是账户 ID 列表")
    return tuple(str(v).strip() for v in value if str(v).strip())


def _timeline_flag(item: dict, kind: str, source_id: str) -> bool:
    """没写 timeline 时，飞书默认不进按天，其余来源默认进。"""
    if "timeline" not in item:
        return kind != "feishu" and kind not in OFFICIAL_KINDS
    value = item.get("timeline")
    if not isinstance(value, bool):
        raise ValueError(f"{source_id} 的 timeline 必须是 true 或 false")
    return value


def require_source(sources: list[Source], source_id: str, *, kind: str | None = None) -> Source:
    by_id = {source.id: source for source in sources}
    source = by_id.get(source_id)
    if source is None:
        known = "、".join(item.id for item in sources)
        raise SourceRejected(f"{source_id} 不在白名单。已配置：{known}")
    if not source.enabled:
        raise SourceRejected(f"{source.id}（{source.name}）在配置里是停用的，拒绝导入")
    if kind is not None and source.kind != kind:
        raise SourceRejected(
            f"{source.id} 的类型是 {source.kind}，不能用 {kind} 导入器。"
            "换对应的命令，或只改配置里的 kind。"
        )
    return source


def enabled_sources(sources: list[Source]) -> list[Source]:
    return [source for source in sources if source.enabled]


def authored_sources(sources: list[Source]) -> list[Source]:
    """启用的、作者写的来源。判断、论点、摘要、段落打分只做这些，公司财报不做。"""
    return [source for source in enabled_sources(sources) if source.kind not in OFFICIAL_KINDS]


def called(sources: list[Source]) -> dict[str, str]:
    """各位作者的叫法 → 全名：「晚点」是「晚点LatePost」。公司财报不是谁写的，没有。"""
    return {
        name: source.author
        for source in sources if source.kind not in OFFICIAL_KINDS for name in (source.author, *source.called) if name
    }


def timeline_sources(sources: list[Source]) -> list[Source]:
    """有发布时间、能进首页按天和日汇总的来源。"""
    return [source for source in sources if source.timeline]


def sync_sources(conn, sources: list[Source]) -> None:
    ids = [source.id for source in sources]
    for source in sources:
        conn.execute(
            """
            INSERT INTO sources (id, name, author, kind, enabled, description, poster_names, picture_names)
            VALUES (%(id)s, %(name)s, %(author)s, %(kind)s, %(enabled)s, %(description)s, %(poster_names)s,
                    %(picture_names)s)
            ON CONFLICT (id) DO UPDATE SET
              name = EXCLUDED.name,
              author = EXCLUDED.author,
              kind = EXCLUDED.kind,
              enabled = EXCLUDED.enabled,
              description = EXCLUDED.description,
              poster_names = EXCLUDED.poster_names,
              picture_names = EXCLUDED.picture_names
            """,
            {
                "id": source.id,
                "name": source.name,
                "author": source.author,
                "kind": source.kind,
                "enabled": source.enabled,
                "description": source.description,
                "poster_names": list(source.poster_names),
                "picture_names": list(source.picture_names),
            },
        )
    conn.execute(
        "UPDATE sources SET enabled = false WHERE NOT (id = ANY(%s))",
        (ids,),
    )
