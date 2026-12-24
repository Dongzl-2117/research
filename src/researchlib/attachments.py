"""作者跟帖子一起发的文件：PDF、电子书、Word、表格。

星球抓取脚本把文件下到归档的 ``files/``，帖子正文里写成 ``- 📎 [名字](../../files/<编号>_<名字>) (5.2 MB)``。
导入时和图片一样按内容哈希存进 ``DATA_DIR/files/``，在 ``article_files`` 记一行；阅读页和接口把那个相对地址换成
``/files/<哈希前 16 位>/<名字>``。同一份文件发过几次只存一份，地址也是同一个。
"""

from __future__ import annotations

import html as html_lib
import re
import shutil
from collections.abc import Iterable
from pathlib import Path
from urllib.parse import quote, unquote

from researchlib.images import sha256_file

HASH_CHARS = 16  # 地址里写哈希的前几位
# 浏览器里能直接看的只有 PDF，别的一律下载。认识的几种写上类型，手机才知道拿哪个应用开；其余按二进制发，
# 存着的网页文件不会在站里当页面打开。
TYPES = {
    ".pdf": "application/pdf",
    ".epub": "application/epub+zip",
    ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    ".xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    ".pptx": "application/vnd.openxmlformats-officedocument.presentationml.presentation",
    ".doc": "application/msword",
    ".xls": "application/vnd.ms-excel",
    ".ppt": "application/vnd.ms-powerpoint",
}
_EXT = re.compile(r"\.[a-z0-9]{1,8}")
# 链接文字里可以有一层方括号（【勿转】不算，那是全角的），地址里可以有一层圆括号。
_MD_LINK = re.compile(r"(?<!!)\[((?:[^\[\]\n]|\[[^\[\]\n]*\])*)\]\((<[^>\n]*>|(?:[^()\s]|\([^()\s]*\))+)\)")
_HREF = re.compile(r"""(<a\b[^>]*?\bhref=")([^"]*)(")""", re.I)
_SCHEME = re.compile(r"[a-z][a-z0-9+.-]*:|//|#|/", re.I)


def _local(dest: str) -> str:
    """正文链接的地址解码以后的样子；外链、站内绝对地址、锚点返回空串。"""
    dest = html_lib.unescape(dest).strip().strip("<>").strip()
    return "" if not dest or _SCHEME.match(dest) else unquote(dest)


def file_links(text: str) -> list[tuple[str, str]]:
    """正文里指向归档 ``files/`` 的链接：(解码后的地址, 文件名)，照出现的先后，不重复。"""
    found: dict[str, str] = {}
    for label, dest in _MD_LINK.findall(text or ""):
        ref = _local(dest)
        if "files" in Path(ref).parts[:-1]:
            found.setdefault(ref, label.strip() or Path(ref).name)
    return list(found.items())


def resolve(ref: str, md_path: Path, roots: Iterable[Path]) -> Path | None:
    """归档里的这个文件。解析后跑出归档的、不是普通文件的不认。"""
    try:
        path = (md_path.parent / ref).resolve()
    except (OSError, ValueError):
        return None
    if not path.is_file() or not any(path.is_relative_to(root.resolve()) for root in roots):
        return None
    return path


def store_file(data_dir: Path, source_id: str, src: Path) -> tuple[str, str]:
    """存一份，返回 (sha256, DATA_DIR/files 下的相对路径)。已经有的不再写。"""
    digest = sha256_file(src)
    ext = src.suffix.lower()
    relative = f"{source_id}/{digest[:2]}/{digest}{ext if _EXT.fullmatch(ext) else '.bin'}"
    dest = Path(data_dir) / "files" / relative
    if not dest.is_file():
        dest.parent.mkdir(parents=True, exist_ok=True)
        # 写完再改名：中途断了不留半个文件，下次照样补。
        partial = dest.with_name(dest.name + ".part")
        shutil.copyfile(src, partial)
        partial.replace(dest)
    return digest, relative


def sync_article_files(
    conn, *, article_id: int, source_id: str, data_dir: Path, refs: list[tuple[str, str, Path | None]],
) -> int:
    """记下这篇的附件，返回这次归档里缺的个数。缺的不抹掉库里已有的；正文里不再提的删掉那一行。不提交。"""
    kept = {
        row["original_ref"]: row
        for row in conn.execute(
            "SELECT original_ref, name, content_hash FROM article_files WHERE article_id = %s", (article_id,)
        ).fetchall()
    }
    gone = set(kept) - {ref for ref, _name, _path in refs}
    if gone:
        conn.execute(
            "DELETE FROM article_files WHERE article_id = %s AND original_ref = ANY(%s)", (article_id, sorted(gone))
        )
    missing = 0
    for ref, name, path in refs:
        try:
            if path is None:
                raise FileNotFoundError(ref)
            digest, relative = store_file(data_dir, source_id, path)
            size = path.stat().st_size
        except OSError:
            missing += 1  # 归档里没有，或者没存下来：帖子照样入库，下次导入再补
            continue
        before = kept.get(ref)
        if before is not None and (before["name"], before["content_hash"]) == (name, digest):
            continue
        conn.execute(
            """
            INSERT INTO article_files (article_id, source_id, original_ref, name, storage_path, content_hash, bytes)
            VALUES (%s, %s, %s, %s, %s, %s, %s)
            ON CONFLICT (article_id, original_ref) DO UPDATE SET
              name = EXCLUDED.name, storage_path = EXCLUDED.storage_path,
              content_hash = EXCLUDED.content_hash, bytes = EXCLUDED.bytes
            """,
            (article_id, source_id, ref, name, relative, digest, size),
        )
    return missing


def address(content_hash: str, name: str) -> str:
    """站内地址。名字写在后面，浏览器的标题栏、下载下来的文件才认得出是什么。"""
    return f"/files/{content_hash[:HASH_CHARS]}/{quote(name, safe='')}"


def addresses(rows) -> dict[str, str]:
    """article_files 的行 → {正文里的地址: 站内地址}。"""
    return {row["original_ref"]: address(row["content_hash"], row["name"]) for row in rows}


def link_html(html: str, mapping: dict[str, str]) -> str:
    """阅读页：正文里指向归档文件的链接换成站内地址。"""
    if not mapping:
        return html

    def replace(match: re.Match[str]) -> str:
        target = mapping.get(_local(match.group(2)))
        return f"{match.group(1)}{html_lib.escape(target)}{match.group(3)}" if target else match.group(0)

    return _HREF.sub(replace, html)


def link_markdown(text: str, mapping: dict[str, str], base: str) -> str:
    """接口给的 markdown：同样换成站内的完整地址。"""
    if not mapping:
        return text

    def replace(match: re.Match[str]) -> str:
        target = mapping.get(_local(match.group(2)))
        return f"[{match.group(1)}]({base}{target})" if target else match.group(0)

    return _MD_LINK.sub(replace, text)
