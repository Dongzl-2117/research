"""从 Markdown 树、微信压缩包或知识星球目录解析文章。"""

from __future__ import annotations

import json
import math
import re
from pathlib import Path
from zoneinfo import ZoneInfo

from researchlib import attachments
from researchlib.ingest.archive import ImageIndex, is_archive_note, iter_files, materialize
from researchlib.ingest.model import ParsedDoc
from researchlib.render import image_destination, image_refs_in
from researchlib.textutil import (
    SHANGHAI,
    basename,
    derive_title,
    normalize_newlines,
    parse_datetime,
    resolve_published_at,
    split_frontmatter,
)
from researchlib.zsxq_title import stored_zsxq_title

_TOPIC_ID = re.compile(r"\d{5,}")
# 星球归档头里的「- topic_id：`45548552554812148` · 原链接：…」。
_HEADER_TOPIC_ID = re.compile(r"topic_id\s*[：:]\s*`?(\d{5,})`?")
# 公众号归档头「- 图片位置：原文页」：正文从公众号原文页取，图就在原文的位置（researchlib.wechat_crawl）。
_HEADER_IMAGES_FROM_PAGE = re.compile(r"(?m)^\s*[-*]\s*图片位置\s*[：:]\s*原文页\s*$")
# 归档头只在正文开头这么多字以内。
_HEADER_SPAN = 2000


def images_from_page(body_md: str) -> bool:
    """归档头写明图在公众号原文的位置。极致了按段估位置的正文没有这一行。"""
    return bool(_HEADER_IMAGES_FROM_PAGE.search((body_md or "")[:_HEADER_SPAN]))


_PATH_YEAR = re.compile(r"^(20\d{2})/")
# Frontmatter keys that resolve_published_at treats as publish dates.
_FRONTMATTER_DATE_KEYS = (
    "date",
    "published_at",
    "published",
    "publish_time",
    "published_time",
    "pub_date",
    "pubDate",
    "datetime",
    "created",
    "created_at",
    "create_time",
    "createTime",
    "ctime",
)


def archive_path_year(relative_id: str) -> int | None:
    """YYYY from archive paths like ``2025/slug`` (Stratechery-style)."""
    match = _PATH_YEAR.match(relative_id.replace("\\", "/"))
    return int(match.group(1)) if match else None


def _scrub_frontmatter_dates(frontmatter: dict) -> dict:
    return {key: value for key, value in frontmatter.items() if key not in _FRONTMATTER_DATE_KEYS}



def read_text_file_safe(path: Path) -> str:
    data = path.read_bytes().replace(b"\x00", b"")
    for encoding in ("utf-8-sig", "utf-8", "gb18030"):
        try:
            return data.decode(encoding)
        except UnicodeDecodeError:
            continue
    return data.decode("utf-8", errors="replace")


# 有的抓取脚本把换行写成字面上的反斜杠 n（极致了部分类型的正文），整篇挤成一行。
# 这一行里有挨着汉字或中文标点的才整行换回换行；英文、代码里的 \n 不动。
_LITERAL_BREAK = re.compile(r"(?<!\\)(?:\\r)?\\n(?:(?:\\r)?\\n)*")
_CJK = re.compile(r"[\u3000-\u303f\u3400-\u9fff\uff00-\uffef]")


def unescape_literal_breaks(text: str) -> str:
    if "\\n" not in text:
        return text
    lines = text.split("\n")
    for index, line in enumerate(lines):
        runs = list(_LITERAL_BREAK.finditer(line))
        if not any(
            _CJK.match(line[run.start() - 1 : run.start()]) or _CJK.match(line[run.end() : run.end() + 1])
            for run in runs
        ):
            continue
        lines[index] = _LITERAL_BREAK.sub(lambda run: "\n" * run.group(0).count("\\n"), line)
    return "\n".join(lines)


def relative_id(path: Path, root: Path) -> str:
    try:
        rel = path.resolve().relative_to(root.resolve())
    except ValueError:
        rel = Path(basename(path.name))
    return rel.as_posix()


def common_root(paths: list[Path]) -> Path:
    if not paths:
        return Path(".")
    parts = [path.parent.resolve().parts for path in paths]
    shared: list[str] = []
    for column in zip(*parts, strict=False):
        if len(set(column)) != 1:
            break
        shared.append(column[0])
    if not shared:
        return paths[0].parent
    return Path(*shared)


def _frontmatter_id(frontmatter: dict) -> str | None:
    for key in ("id", "article_id", "topic_id", "msgid"):
        value = frontmatter.get(key)
        if value is not None and str(value).strip():
            return str(value).strip()
    return None


def _first_value(node: dict, keys: tuple[str, ...]):
    for key in keys:
        value = node.get(key)
        if value not in (None, ""):
            return value
    return None


def _iter_dicts(data, depth: int = 0):
    if depth > 8:
        return
    if isinstance(data, dict):
        yield data
        for value in data.values():
            yield from _iter_dicts(value, depth + 1)
    elif isinstance(data, list):
        for item in data[:50]:
            yield from _iter_dicts(item, depth + 1)


def _topic_title(node: dict) -> str | None:
    title = node.get("title")
    if isinstance(title, str) and title.strip():
        return title.strip()
    for key in ("talk", "question", "task", "solution"):
        child = node.get(key)
        if not isinstance(child, dict):
            continue
        child_title = child.get("title")
        if isinstance(child_title, str) and child_title.strip():
            return child_title.strip()
    return None


def _topic_time(node: dict):
    found = _first_value(node, ("create_time", "createTime", "created_at", "publish_time", "published_at"))
    if found not in (None, ""):
        return found
    for key in ("topic", "talk", "question"):
        child = node.get(key)
        if isinstance(child, dict):
            found = _first_value(child, ("create_time", "createTime", "created_at", "publish_time"))
            if found not in (None, ""):
                return found
    return None


_ZSXQ_TAG = re.compile(r"<e\b([^>]*)/?>", re.I)
_ZSXQ_ATTR = re.compile(r"""(\w+)\s*=\s*["']([^"']*)["']""")
_ANY_TAG = re.compile(r"</?[A-Za-z!][^>]*>")  # 「PE<15」里的是小于号，见 textutil._TAG
_KEEP_CHARS = re.compile(r"[0-9A-Za-z一-鿿]+")
# 知识星球导入时接在正文后面的一节。重新导入时只有这一节变了（多了回复）不算改稿，见 revisions.split_comments。
COMMENTS_MARKER = "\n\n## 评论里的回复\n\n"


def zsxq_text(raw: object) -> str:
    """知识星球正文和评论里的标记：话题、链接换成它们的文字，@某人去掉（不留其他读者的名字）。"""
    import html as html_lib
    from urllib.parse import unquote

    def replace(match: re.Match[str]) -> str:
        attrs = {key.lower(): value for key, value in _ZSXQ_ATTR.findall(match.group(1))}
        if attrs.get("type") == "mention":
            return ""
        return unquote(attrs.get("title") or "")

    text = _ZSXQ_TAG.sub(replace, str(raw or ""))
    text = _ANY_TAG.sub("", text)
    return html_lib.unescape(text).strip()


def _poster(node: dict) -> dict:
    """这条话题是谁发的。问答看回答的人（星主），普通帖看 talk 的作者（可能是网友）。"""
    for key in ("talk", "answer", "task", "solution"):
        child = node.get(key)
        if isinstance(child, dict) and isinstance(child.get("owner"), dict):
            owner = child["owner"]
            name = str(owner.get("name") or "").strip()
            user_id = owner.get("user_id")
            if name or user_id not in (None, ""):
                return {
                    "poster_name": name,
                    "poster_id": "" if user_id in (None, "") else str(user_id),
                }
    owner = node.get("owner")
    if isinstance(owner, dict):
        name = str(owner.get("name") or "").strip()
        user_id = owner.get("user_id")
        if name or user_id not in (None, ""):
            return {
                "poster_name": name,
                "poster_id": "" if user_id in (None, "") else str(user_id),
            }
    return {}


def _owner_id(node: dict) -> str | None:
    """这条话题是谁发的：普通话题看 talk 的作者，问答看回答的人（星主）。"""
    for key in ("talk", "answer", "task", "solution"):
        child = node.get(key)
        if isinstance(child, dict) and isinstance(child.get("owner"), dict):
            user = child["owner"].get("user_id")
            if user not in (None, ""):
                return str(user)
    owner = node.get("owner")
    if isinstance(owner, dict) and owner.get("user_id") not in (None, ""):
        return str(owner["user_id"])
    return None


def _comments(node: dict) -> list[dict]:
    """话题下的评论，楼中楼摊平，按原来的顺序。"""
    found: list[dict] = []
    for key in ("show_comments", "comments"):
        items = node.get(key)
        if not isinstance(items, list):
            continue
        for item in items:
            if not isinstance(item, dict):
                continue
            found.append(item)
            for reply in item.get("replied_comments") or []:
                if isinstance(reply, dict):
                    found.append(reply)
        if found:
            break
    return found


def _user(comment: dict, key: str) -> str | None:
    value = comment.get(key)
    if isinstance(value, dict) and value.get("user_id") not in (None, ""):
        return str(value["user_id"])
    return None


def author_reply_records(node: dict) -> list[dict]:
    """按来源保留回复身份、发表时间和问答内容。没有发表时间时保留空值。"""
    owner = _owner_id(node)
    if owner is None:
        return []
    comments = _comments(node)
    records: list[dict] = []
    for index, comment in enumerate(comments):
        if _user(comment, "owner") != owner:
            continue
        reply = zsxq_text(comment.get("text"))
        if not reply:
            continue
        question = ""
        target = _user(comment, "repliee")
        if target and target != owner:
            for earlier in reversed(comments[:index]):
                if _user(earlier, "owner") == target:
                    question = zsxq_text(earlier.get("text"))
                    break
        moment = parse_datetime(_topic_time(comment))
        records.append({
            "reply_id": str(comment.get("comment_id") or "") or None,
            "published_at": moment.isoformat() if moment else None,
            "text": reply,
            "question": question,
        })
    return records


def author_replies(node: dict) -> list[tuple[str, str]]:
    return [(item["question"], item["text"]) for item in author_reply_records(node)]


def comments_section(pairs: list[tuple[str, str]], body: str, author: str = "方伟") -> str:
    """接在正文后面的「评论里的回复」，标签与正文同一套「网友：」「方伟：」。

    正文里已经有的回复（导出时带上了评论）不重复。
    """
    seen = "".join(_KEEP_CHARS.findall(body or ""))
    lines: list[str] = []
    for question, reply in pairs:
        key = "".join(_KEEP_CHARS.findall(reply))[:30]
        if not key or key in seen:
            continue
        seen += key
        if question:
            lines.append(f"网友：{question}")
        # 全文一种对话体：星主答写成「方伟：」，读者问写成「网友：」。
        lines.append(f"{author}：{reply}")
    if not lines:
        return ""
    return COMMENTS_MARKER + "\n\n".join(lines) + "\n"


def extract_zsxq_topics(data: object) -> list[dict]:
    """一个 JSON 里可能是单条话题，也可能是嵌套的 topics 列表。"""
    topics: list[dict] = []
    seen: set[str] = set()
    for node in _iter_dicts(data):
        topic_id = _first_value(node, ("topic_id", "topicId"))
        if topic_id in (None, ""):
            continue
        topic_id = str(topic_id)
        if topic_id in seen:
            continue
        seen.add(topic_id)
        topics.append(
            {
                "topic_id": topic_id,
                "create_time": _topic_time(node),
                "title": _topic_title(node),
                "replies": author_reply_records(node),
                **_poster(node),
            }
        )
    if topics:
        return topics
    if not isinstance(data, dict):
        return []
    merged_time = None
    merged_title = None
    for node in _iter_dicts(data):
        if merged_time is None:
            merged_time = _topic_time(node)
        if merged_title is None:
            merged_title = _topic_title(node)
    if merged_time is None and merged_title is None:
        return []
    return [{"topic_id": None, "create_time": merged_time, "title": merged_title}]


def extract_zsxq_meta(data: object) -> dict:
    topics = extract_zsxq_topics(data)
    return topics[0] if topics else {}


def _keep_topic(index: dict[str, dict], key: str, meta: dict) -> None:
    current = index.get(key)
    if current is None or (current.get("create_time") in (None, "") and meta.get("create_time") not in (None, "")):
        index[key] = meta


def load_raw_index(raw_files: list[Path]) -> dict[str, dict]:
    index: dict[str, dict] = {}
    for path in raw_files:
        try:
            data = json.loads(read_text_file_safe(path))
        except json.JSONDecodeError:
            continue
        metas = extract_zsxq_topics(data)
        if not metas:
            continue
        _keep_topic(index, path.stem, metas[0])
        for meta in metas:
            topic_id = meta.get("topic_id")
            if topic_id:
                _keep_topic(index, str(topic_id), meta)
    return index


def select_raw_json(paths: list[Path]) -> list[Path]:
    """话题 JSON。raw/topics/*.json 也要，不能只因为 raw/ 根上有 group.json、state.json 就停住。

    以前 `parent.name == "raw"` 的列表非空时就不再看子目录，create_time 全部丢成文件名零点。
    topics 里的单篇放前面，同一个 topic_id 先被收进索引。
    """
    under = [path for path in paths if "raw" in path.parts[:-1]]
    chosen = under or list(paths)

    def rank(path: Path) -> tuple[int, str]:
        return (0 if "topics" in path.parts else 1, path.as_posix())

    return sorted(chosen, key=rank)


def header_topic_id(body: str) -> str | None:
    """归档头里写的话题号。只看开头那一段，正文里引用别的话题不算。"""
    match = _HEADER_TOPIC_ID.search((body or "")[:2000])
    return match.group(1) if match else None


def _match_raw(path: Path, index: dict[str, dict]) -> dict:
    if path.stem in index:
        return index[path.stem]
    for topic_id in _TOPIC_ID.findall(path.stem):
        if topic_id in index:
            return index[topic_id]
    return {}


def _dedupe_ids(docs: list[ParsedDoc], errors: list[str]) -> None:
    seen: set[str] = set()
    for doc in docs:
        external_id = doc.external_id
        if external_id not in seen:
            seen.add(external_id)
            continue
        suffix = 2
        while f"{external_id}-{suffix}" in seen:
            suffix += 1
        new_id = f"{external_id}-{suffix}"
        errors.append(f"外部 id 重复，{external_id} 改成 {new_id}")
        doc.external_id = new_id
        seen.add(new_id)


def parse_markdown_files(
    files: list[Path],
    *,
    roots: list[Path],
    images: ImageIndex,
    id_mode: str,
    raw_index: dict[str, dict] | None = None,
    owners: tuple[str, ...] = (),
) -> tuple[list[ParsedDoc], list[str]]:
    docs: list[ParsedDoc] = []
    errors: list[str] = []
    text_root = common_root(files)
    for path in files:
        try:
            doc = _parse_one_file(
                path,
                roots=roots,
                images=images,
                id_mode=id_mode,
                raw_index=raw_index,
                owners=owners,
                text_root=text_root,
                errors=errors,
            )
        except Exception as exc:  # noqa: BLE001 坏的一篇只记一条，别的照常导入（审核 I5）
            errors.append(f"{path}: 解析出错，跳过这一篇（{type(exc).__name__}: {exc}）")
            continue
        if doc is not None:
            docs.append(doc)
    _dedupe_ids(docs, errors)
    return docs, errors


def _parse_one_file(
    path: Path,
    *,
    roots: list[Path],
    images: ImageIndex,
    id_mode: str,
    raw_index: dict[str, dict] | None,
    owners: tuple[str, ...],
    text_root: Path,
    errors: list[str],
) -> ParsedDoc | None:
    try:
        original = unescape_literal_breaks(read_text_file_safe(path))
    except OSError as exc:
        errors.append(f"{path}: {exc}")
        return None
    frontmatter, body = split_frontmatter(original)
    body = normalize_newlines(body)
    raw_meta = _match_raw(path, raw_index or {})
    title = derive_title(frontmatter, body, path.name, raw_meta.get("title"))
    if id_mode == "zsxq":
        # 导出标题是空的、被省略号截断，或只是正文开头的十几个字时，能从正文收成一句就写入。
        # 兜底标题留到页面上现算。
        replacement = stored_zsxq_title(title, body, owners=owners)
        if replacement:
            title = replacement
    if id_mode == "path":
        root = _owning_root(path, roots) or text_root
        external_id = _frontmatter_id(frontmatter) or relative_id(path, root)
        parent = str(Path(external_id).parent.as_posix())
        if parent == ".":
            parent = ""
    elif id_mode == "zsxq":
        external_id = str(raw_meta.get("topic_id") or _frontmatter_id(frontmatter) or path.stem)
        parent = ""
    else:
        external_id = _frontmatter_id(frontmatter) or relative_id(path, text_root)
        parent = str(Path(external_id).parent.as_posix())
        if parent == ".":
            parent = ""
    published, date_source, time_known = resolve_published_at(
        frontmatter=frontmatter,
        hints=raw_meta,
        filename=path.name,
        text=original,
    )
    path_year_mismatch = False
    path_year = archive_path_year(external_id) if id_mode == "path" else None
    if (
        path_year is not None
        and published is not None
        and date_source == "frontmatter"
        and published.astimezone(SHANGHAI).year != path_year
        and not (
            time_known and frontmatter.get("clock_source") == "rss_pub_date"
            and frontmatter.get("url") == f"https://stratechery.com/{external_id}/"
            and published.astimezone(ZoneInfo("America/New_York")).year == path_year
        )
    ):
        # Crawl often stamps the fetch day into frontmatter while the file
        # still lives under the real archive year (e.g. 2025/slug.md with
        # date: 2026-10-21). Drop those dates so we do not pile wrong days
        # on the author page; repair_stratechery_dates can fill from WP.
        path_year_mismatch = True
        published, date_source, time_known = resolve_published_at(
            frontmatter=_scrub_frontmatter_dates(frontmatter),
            hints=raw_meta,
            filename=path.name,
            text=original,
        )
        if date_source == "frontmatter":
            published, date_source, time_known = None, "", False
    refs: list[tuple[str, Path | None]] = []
    seen_refs: set[str] = set()
    for ref in image_refs_in(original):
        dest = image_destination(ref)
        if not dest or dest.startswith(("http://", "https://", "//", "data:")):
            continue
        if dest in seen_refs:
            continue
        seen_refs.add(dest)
        refs.append((dest, images.resolve(ref, path)))
    files = [(ref, name, attachments.resolve(ref, path, roots)) for ref, name in attachments.file_links(original)]
    full_md = normalize_newlines(original)
    if id_mode == "zsxq":
        # 评论区只留来源作者（owners，不给时按方伟）；其他人的仍在 inbox / raw，可逆。
        # 有话题 JSON 时，星主在楼中楼里的回复连同读者那句接进下面的「评论里的回复」，列表里不重复；
        # 没有 JSON（乘风破浪的归档）就留在列表里。
        from researchlib.zsxq_comments import filter_host_comments_markdown

        full_md = filter_host_comments_markdown(full_md, owners, replies="replies" not in raw_meta)
    stored_meta: dict = {
        "format": "markdown",
        "parent": parent,
        "filename": path.name,
    }
    if images_from_page(full_md):
        stored_meta["images"] = "page"
    if id_mode == "zsxq" and raw_meta.get("replies"):
        # 星主在评论里回答读者的话往往比正文更直接：接在正文后面，进检索和问库。
        author = owners[0] if owners else "方伟"
        records = raw_meta["replies"]
        stored_meta["author_replies"] = records
        section = comments_section([(item["question"], item["text"]) for item in records], full_md, author)
        if section:
            full_md = full_md.rstrip("\n") + "\n" + section
            stored_meta["comment_replies"] = (
                section.count(f"{author}：")
                + section.count("作者答：")
                + section.count("作者补充：")
            )
    topic_id = raw_meta.get("topic_id") or (header_topic_id(body) if id_mode == "zsxq" else None)
    if topic_id:
        # 去重按「同一来源、同一话题号」认同一篇。没读到 raw/ 时从归档头里取。
        stored_meta["topic_id"] = topic_id
    poster_name = str(raw_meta.get("poster_name") or "").strip()
    if poster_name:
        stored_meta["poster_name"] = poster_name
    poster_id = str(raw_meta.get("poster_id") or "").strip()
    if poster_id:
        stored_meta["poster_id"] = poster_id
    create_time = raw_meta.get("create_time")
    if create_time not in (None, ""):
        if isinstance(create_time, float) and not math.isfinite(create_time):
            # NaN、Infinity 写不进 jsonb，存成字面（审核 I5）。
            stored_meta["create_time"] = str(create_time)
        elif isinstance(create_time, (str, int, float, bool)):
            stored_meta["create_time"] = create_time
        else:
            stored_meta["create_time"] = str(create_time)
    if date_source:
        stored_meta["date_source"] = date_source
    stored_meta["time_known"] = time_known
    if path_year_mismatch:
        stored_meta["path_year_mismatch"] = True
        stored_meta["path_year"] = path_year
    return ParsedDoc(
        external_id=external_id[:500],
        title=title,
        published_at=published,
        body_md=full_md,
        raw_meta=stored_meta,
        image_refs=refs,
        file_refs=files,
    )


def _owning_root(path: Path, roots: list[Path]) -> Path | None:
    resolved = path.resolve()
    owners = []
    for root in roots:
        try:
            resolved.relative_to(root.resolve())
        except ValueError:
            continue
        owners.append(root)
    if not owners:
        return None
    owners.sort(key=lambda item: len(item.resolve().parts), reverse=True)
    return owners[0]


def parse_archive(
    input_path: Path,
    work: Path,
    *,
    id_mode: str,
    owners: tuple[str, ...] = (),
    skip_notes: bool = True,
) -> tuple[list[ParsedDoc], list[str], int, int]:
    """owners：星球评论区只留这些名字（zsxq_comments.source_owners）。不给时按方伟。

    skip_notes：归档的 README、INDEX 不是文章，不导入（archive.is_archive_note）。
    飞书这类文档树传 False：一层目录自己的那一页可能就叫 index.md。
    """
    roots = materialize(input_path, work)
    markdown, images, raw_json = iter_files(roots)
    if id_mode == "zsxq":
        md_dirs = [root / "md" for root in roots if (root / "md").is_dir()]
        if md_dirs:
            chosen = []
            for directory in md_dirs:
                chosen.extend(
                    path
                    for path in directory.rglob("*")
                    if path.is_file() and not path.is_symlink() and path.suffix.lower() in {".md", ".markdown"}
                )
            if chosen:
                markdown = chosen
        raw_index = load_raw_index(select_raw_json(raw_json))
    else:
        raw_index = {}
    if skip_notes:
        markdown = [path for path in markdown if not is_archive_note(path.name)]
    index = ImageIndex(images, roots)
    docs, errors = parse_markdown_files(
        markdown,
        roots=roots,
        images=index,
        id_mode=id_mode,
        raw_index=raw_index,
        owners=owners,
    )
    return docs, errors, len(markdown), len(images)
